"""Knowledge bases under portal-access grants, and the cross-resource access page behind them:
the resource catalogue, batch changes, the reverse lookup by subject and the paged directory."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from uuid import UUID

import pytest
import sqlalchemy as sa
from flask import Blueprint, Flask
from sqlalchemy.orm import Session

from controllers.staffos import portal_access_api
from libs.login import AccountWithTenant
from machinery.context import RequestContext
from models.account import TenantAccountRole
from models.dataset import Dataset
from services.knowledge.dataset_access import (
    DatasetAccessDeniedError,
    DatasetAccessRecord,
    DatasetAccessService,
    DatasetAccessSnapshot,
)
from services.rbac import builtin
from services.rbac import contracts as rbac_service
from staffos.portal_access import catalog, directory, filters, grants, guard, policy
from staffos.portal_access.identity import GatewayCredentials
from staffos.portal_access.models import GrantLevel, ResourceGrant, ResourceGrantAudit, ResourceType, SubjectType
from tests.unit_tests.staffos.portal_access.support import (
    ALL_AGENT_CODES,
    TENANT,
    FakeDirectory,
    grant,
    join,
    make_agent,
    make_app,
    make_dataset,
    make_identity,
    make_skill,
    new_id,
)

ME = new_id()
OWNER = new_id()
CREDS = GatewayCredentials("sess", "UA")


class TestDatasetPolicy:
    def test_every_upstream_dataset_key_is_known(self):
        assert set(policy.DATASET_KEYS) == set(builtin._BUILTIN_DATASET_OWNER_KEYS)

    def test_levels_never_include_deleting_or_managing_access(self):
        for level in GrantLevel:
            keys = policy.LEVEL_KEYS[ResourceType.DATASET][level]
            assert keys <= policy.FULL_KEYS[ResourceType.DATASET]
            assert not keys & {"dataset.acl.delete", "dataset.acl.access_config"}
        view = policy.LEVEL_KEYS[ResourceType.DATASET][GrantLevel.VIEW]
        assert "dataset.acl.pipeline_test" in view  # hit testing reads
        assert "dataset.acl.edit" not in view

    def test_creator_and_maintainer_own_it(self, sqlite_session: Session):
        created = make_dataset(sqlite_session, created_by=ME)
        maintained = make_dataset(sqlite_session, created_by=OWNER, maintainer=ME)
        granted = make_dataset(sqlite_session, created_by=OWNER)
        grant(sqlite_session, granted, resource_type=ResourceType.DATASET, level=GrantLevel.EDIT)
        sqlite_session.commit()
        held = policy.effective_keys(sqlite_session, TENANT, ME, make_identity(), ResourceType.DATASET)
        assert held[created] == held[maintained] == policy.FULL_KEYS[ResourceType.DATASET]
        assert "dataset.acl.edit" in held[granted]
        assert "dataset.acl.delete" not in held[granted]
        assert policy.can_manage(sqlite_session, TENANT, ME, make_identity(), ResourceType.DATASET, maintained)
        assert not policy.can_manage(sqlite_session, TENANT, ME, make_identity(), ResourceType.DATASET, granted)


@pytest.fixture
def subject(monkeypatch: pytest.MonkeyPatch):
    def as_subject(role: TenantAccountRole = TenantAccountRole.EDITOR, identity=None) -> None:
        account = SimpleNamespace(id=ME, role=role)
        monkeypatch.setattr(filters, "_subject", lambda: (account, TENANT, identity or make_identity()))

    return as_subject


class TestDatasetFilters:
    def _listed(self, session: Session) -> set[str]:
        stmt = sa.select(Dataset).where(Dataset.tenant_id == TENANT)
        governed = filters._filter_dataset_list(None, stmt=stmt)
        assert governed is not None
        return {str(row.id) for row in session.scalars(governed)}

    def test_lists_what_is_owned_or_granted_whatever_its_own_setting(self, sqlite_session: Session, subject):
        mine = make_dataset(sqlite_session, created_by=ME)
        granted_only_me = make_dataset(sqlite_session, created_by=OWNER, permission="only_me")
        all_members = make_dataset(sqlite_session, created_by=OWNER, permission="all_team_members")
        grant(sqlite_session, granted_only_me, resource_type=ResourceType.DATASET)
        sqlite_session.commit()
        subject()
        assert self._listed(sqlite_session) == {mine, granted_only_me}
        assert all_members not in self._listed(sqlite_session)

    def test_admins_list_everything(self, sqlite_session: Session, subject):
        make_dataset(sqlite_session, created_by=OWNER)
        sqlite_session.commit()
        subject(TenantAccountRole.ADMIN)
        assert len(self._listed(sqlite_session)) == 1

    def test_without_an_identity_upstream_rules_apply(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(filters, "_subject", lambda: None)
        assert filters._filter_dataset_list(None, stmt=sa.select(Dataset)) is None
        assert filters._skip_dataset_permission_check(True) is True

    def test_upstream_per_dataset_check_stands_down(self, subject):
        subject()
        assert filters._skip_dataset_permission_check(True) is False

    @pytest.mark.parametrize("role", [TenantAccountRole.ADMIN, TenantAccountRole.EDITOR])
    def test_dataset_access_service_stands_down_too(self, monkeypatch: pytest.MonkeyPatch, subject, role):
        """Detail, documents and segments go through ``DatasetAccessService``, not ``DatasetService``:
        an administrator (or grantee) opening someone else's only-me knowledge base is not refused."""
        roles = SimpleNamespace(get_legacy_role=lambda **_: role.value)
        service = DatasetAccessService(
            datasets=SimpleNamespace(), workspace_roles=roles, legacy_permissions_enabled=True
        )
        context = RequestContext(request_id="r", trace_id=None, account_id=ME, active_workspace_id=TENANT)
        snapshot = DatasetAccessSnapshot(
            dataset=DatasetAccessRecord(id="d", workspace_id=TENANT, maintainer_id=OWNER, permission="only_me"),
            actor_has_partial_access=False,
        )

        monkeypatch.setattr(filters, "_subject", lambda: None)
        with pytest.raises(DatasetAccessDeniedError):
            service.check_access(context, snapshot)

        subject(role)
        assert service.check_access(context, snapshot).id == "d"

    def test_one_dataset_is_answered_alone(self, sqlite_session: Session, subject):
        dataset_id = make_dataset(sqlite_session, created_by=OWNER)
        grant(sqlite_session, dataset_id, resource_type=ResourceType.DATASET)
        sqlite_session.commit()
        subject()
        result = filters._filter_my_permissions(
            rbac_service.MyPermissionsResponse(),
            tenant_id=TENANT,
            account_id=ME,
            dataset_id=dataset_id,
            session=sqlite_session,
        )
        keys = result.dataset.permission_keys_by_resource_ids([dataset_id])[dataset_id]
        assert "dataset.acl.readonly" in keys
        assert "dataset.acl.edit" not in keys
        assert result.agent == rbac_service.ResourcePermissionSnapshot()


class TestDatasetGuard:
    @pytest.fixture
    def dataset_app(self) -> Flask:
        app = Flask(__name__)
        bp = Blueprint("console", __name__)

        @bp.route("/datasets/<uuid:dataset_id>", methods=["GET", "PATCH", "DELETE"])
        def dataset(dataset_id: UUID) -> str:
            return str(dataset_id)

        @bp.route("/rag/pipelines/<uuid:pipeline_id>/variables", methods=["GET", "DELETE"])
        def pipeline(pipeline_id: UUID) -> str:
            return str(pipeline_id)

        app.register_blueprint(bp)
        return app

    def _run(self, app: Flask, method: str, path: str, *, view=None, view_class: str | None = None, monkeypatch):
        monkeypatch.setattr(guard, "_view_method", lambda: view)
        monkeypatch.setattr(guard, "_view_class_name", lambda: view_class)
        with app.test_request_context(path, method=method):
            from flask import request

            request.url_rule, request.view_args = app.url_map.bind("").match(path, method=method, return_rule=True)
            return guard.enforce_dataset(TENANT, ME, make_identity())

    def test_the_scene_names_the_key_and_deleting_stays_with_the_owner(self, dataset_app, monkeypatch):
        from controllers.console.datasets.datasets import DatasetApi
        from controllers.console.datasets.hit_testing import HitTestingApi

        dataset_id = new_id()
        cases = [
            ("GET", DatasetApi.get, None, "dataset.acl.readonly"),
            ("PATCH", DatasetApi.patch, None, "dataset.acl.edit"),
            ("DELETE", DatasetApi.delete, "controllers.console.datasets.datasets.DatasetApi", "dataset.acl.delete"),
            ("POST", HitTestingApi.post, None, "dataset.acl.pipeline_test"),
        ]
        for method, view, view_class, key in cases:
            monkeypatch.setattr(guard, "_view_class_name", lambda vc=view_class: vc)
            with dataset_app.test_request_context(f"/datasets/{dataset_id}", method=method):
                from flask import request

                request.view_args = {"dataset_id": UUID(dataset_id)}
                assert guard.dataset_requirement(TENANT, view) == (dataset_id, key), method

    def test_viewers_read_editors_change_owners_delete(self, sqlite_session: Session, dataset_app, monkeypatch):
        viewed = make_dataset(sqlite_session, created_by=OWNER)
        edited = make_dataset(sqlite_session, created_by=OWNER)
        mine = make_dataset(sqlite_session, created_by=ME)
        grant(sqlite_session, viewed, resource_type=ResourceType.DATASET)
        grant(sqlite_session, edited, resource_type=ResourceType.DATASET, level=GrantLevel.EDIT)
        sqlite_session.commit()
        delete_view = "controllers.console.datasets.datasets.DatasetApi"
        run = lambda method, dataset_id, **kw: self._run(  # noqa: E731
            dataset_app, method, f"/datasets/{dataset_id}", monkeypatch=monkeypatch, **kw
        )
        assert run("GET", viewed) is None
        assert run("PATCH", viewed).status_code == 403
        assert run("PATCH", edited) is None
        assert run("DELETE", edited, view_class=delete_view).status_code == 403
        assert run("DELETE", mine, view_class=delete_view) is None

    def test_strangers_are_refused_and_missing_ones_left_to_the_route(
        self, sqlite_session: Session, dataset_app, monkeypatch
    ):
        theirs = make_dataset(sqlite_session, created_by=OWNER)
        sqlite_session.commit()
        assert self._run(dataset_app, "GET", f"/datasets/{theirs}", monkeypatch=monkeypatch).status_code == 403
        assert self._run(dataset_app, "GET", f"/datasets/{new_id()}", monkeypatch=monkeypatch) is None

    def test_unannotated_pipeline_routes_follow_their_knowledge_base(
        self, sqlite_session: Session, dataset_app, monkeypatch
    ):
        pipeline_id = new_id()
        dataset_id = make_dataset(sqlite_session, created_by=OWNER, pipeline_id=pipeline_id)
        grant(sqlite_session, dataset_id, resource_type=ResourceType.DATASET)
        sqlite_session.commit()
        monkeypatch.setattr(guard, "get_session_maker", lambda: lambda: _Borrowed(sqlite_session))
        path = f"/rag/pipelines/{pipeline_id}/variables"
        assert self._run(dataset_app, "GET", path, monkeypatch=monkeypatch) is None
        assert self._run(dataset_app, "DELETE", path, monkeypatch=monkeypatch).status_code == 403


class _Borrowed:
    """A context manager lending the test's session without closing it."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def __enter__(self) -> Session:
        return self.session

    def __exit__(self, *_: object) -> None:
        return None


def _resource(session: Session, resource_type: ResourceType, resource_id: str) -> tuple[ResourceType, str]:
    assert grants.load_resource(session, TENANT, resource_type, resource_id) is not None
    return resource_type, resource_id


def _org(subject_id: str = "100", level: str = "view", **extra) -> grants.SubjectGrant:
    (parsed,) = grants.parse([{"subject_type": "org", "subject_id": subject_id, "level": level, **extra}])
    return parsed


def _change(session: Session, targets, add=(), remove=(), identity=None):
    return grants.change_many(
        session,
        TENANT,
        account_id=ME,
        identity=identity or make_identity(),
        credentials=CREDS,
        client=FakeDirectory(),  # type: ignore[arg-type]
        targets=list(targets),
        add=list(add),
        remove=list(remove),
    )


class TestBatch:
    def test_adds_to_each_managed_resource_and_reports_the_rest(self, sqlite_session: Session):
        app_id = make_app(sqlite_session, created_by=ME, mode="workflow")
        dataset_id = make_dataset(sqlite_session, created_by=ME)
        theirs = make_skill(sqlite_session, created_by=OWNER)
        grant(sqlite_session, dataset_id, resource_type=ResourceType.DATASET, subject_id="2002")
        sqlite_session.commit()
        targets = [
            _resource(sqlite_session, ResourceType.APP, app_id),
            _resource(sqlite_session, ResourceType.DATASET, dataset_id),
            _resource(sqlite_session, ResourceType.SKILL, theirs),
            (ResourceType.AGENT, new_id()),
        ]
        outcomes = _change(sqlite_session, targets, add=[_org(level="edit")])
        assert [(o.resource_type, o.ok, o.code) for o in outcomes] == [
            (ResourceType.APP, True, ""),
            (ResourceType.DATASET, True, ""),
            (ResourceType.SKILL, False, "forbidden"),
            (ResourceType.AGENT, False, "not_found"),
        ]
        rows = sqlite_session.scalars(sa.select(ResourceGrant).where(ResourceGrant.resource_id == dataset_id)).all()
        # Merged, not replaced: the grant that was there stays.
        assert sorted((r.subject_id, r.subject_name, r.level) for r in rows) == [
            ("100", "平台部", "edit"),
            ("2002", "", "view"),
        ]
        events = sqlite_session.scalars(sa.select(ResourceGrantAudit.event)).all()
        assert events == ["grants.batch", "grants.batch"]

    def test_removes_and_leaves_unchanged_resources_unaudited(self, sqlite_session: Session):
        dataset_id = make_dataset(sqlite_session, created_by=ME)
        untouched = make_dataset(sqlite_session, created_by=ME)
        grant(
            sqlite_session,
            dataset_id,
            resource_type=ResourceType.DATASET,
            subject_type=SubjectType.ORG,
            subject_id="100",
        )
        sqlite_session.commit()
        outcomes = _change(
            sqlite_session,
            [(ResourceType.DATASET, dataset_id), (ResourceType.DATASET, untouched)],
            remove=[(SubjectType.ORG, "100")],
        )
        assert all(o.ok for o in outcomes)
        assert sqlite_session.scalar(sa.select(sa.func.count()).select_from(ResourceGrant)) == 0
        assert sqlite_session.scalars(sa.select(ResourceGrantAudit.resource_id)).all() == [dataset_id]

    @pytest.mark.parametrize(
        ("add", "remove", "code"),
        [
            ([], [], "invalid_grants"),
            ([_org()], [(SubjectType.ORG, "100")], "invalid_grants"),
            ([_org("999")], [], "subject_out_of_scope"),
        ],
    )
    def test_malformed_or_out_of_scope_batches_are_refused_whole(self, sqlite_session: Session, add, remove, code):
        dataset_id = make_dataset(sqlite_session, created_by=ME)
        sqlite_session.commit()
        with pytest.raises(grants.GrantError) as raised:
            _change(sqlite_session, [(ResourceType.DATASET, dataset_id)], add=add, remove=remove)
        assert raised.value.code == code
        assert sqlite_session.scalar(sa.select(sa.func.count()).select_from(ResourceGrant)) == 0


class TestCatalog:
    def test_owners_see_their_own_with_the_grants_on_each(self, sqlite_session: Session):
        mine = make_app(sqlite_session, created_by=ME, mode="workflow", name="周报")
        make_app(sqlite_session, created_by=OWNER, mode="workflow", name="别人的")
        agent_app = make_app(sqlite_session, created_by=ME, mode="agent", name="agent-app")
        make_agent(sqlite_session, created_by=ME, app_id=agent_app)
        grant(sqlite_session, mine, resource_type=ResourceType.APP, subject_type=SubjectType.ORG, subject_id="100")
        sqlite_session.commit()
        items, total = catalog.managed_resources(sqlite_session, TENANT, ME, make_identity(), ResourceType.APP)
        assert total == 1
        assert [(i.id, i.name, [g.subject_id for g in i.grants]) for i in items] == [(mine, "周报", ["100"])]

    def test_admins_see_everything_and_keywords_narrow(self, sqlite_session: Session):
        join(sqlite_session, ME, TenantAccountRole.ADMIN)
        make_dataset(sqlite_session, created_by=OWNER, name="合同库")
        make_dataset(sqlite_session, created_by=OWNER, name="制度库")
        sqlite_session.commit()
        _, total = catalog.managed_resources(sqlite_session, TENANT, ME, make_identity(), ResourceType.DATASET)
        assert total == 2
        items, total = catalog.managed_resources(
            sqlite_session, TENANT, ME, make_identity(), ResourceType.DATASET, keyword="合同"
        )
        assert (total, [i.name for i in items]) == (1, ["合同库"])

    def test_agents_need_the_grant_function(self, sqlite_session: Session):
        make_agent(sqlite_session, created_by=ME)
        sqlite_session.commit()
        no_grant = make_identity(codes=ALL_AGENT_CODES - {"agentstudio:agent:grant"})
        assert catalog.managed_resources(sqlite_session, TENANT, ME, no_grant, ResourceType.AGENT) == ([], 0)
        assert catalog.managed_resources(sqlite_session, TENANT, ME, make_identity(), ResourceType.AGENT)[1] == 1

    def test_holdings_list_what_names_the_subject_on_managed_resources(self, sqlite_session: Session):
        dataset_id = make_dataset(sqlite_session, created_by=ME, name="合同库")
        skill_id = make_skill(sqlite_session, created_by=ME, name="周报生成")
        theirs = make_dataset(sqlite_session, created_by=OWNER)
        for resource_type, resource_id in [
            (ResourceType.DATASET, dataset_id),
            (ResourceType.SKILL, skill_id),
            (ResourceType.DATASET, theirs),
        ]:
            grant(sqlite_session, resource_id, resource_type=resource_type, subject_id="2002", level=GrantLevel.EDIT)
        sqlite_session.commit()
        holdings = catalog.subject_holdings(sqlite_session, TENANT, ME, make_identity(), SubjectType.USER, "2002")
        assert [(h.resource_type, h.resource_name, h.grant.level) for h in holdings] == [
            (ResourceType.DATASET, "合同库", "edit"),
            (ResourceType.SKILL, "周报生成", "edit"),
        ]


class TestDirectory:
    def test_users_are_browsed_without_a_keyword_and_rechecked(self):
        users, total = directory.browse_users(FakeDirectory(), CREDS, make_identity(), "")  # type: ignore[arg-type]
        assert [u.id for u in users] == ["2002"]
        assert total == 2

    def test_a_grantor_in_no_organization_browses_nobody(self):
        nobody = make_identity(org_styles=())
        assert directory.browse_users(FakeDirectory(), CREDS, nobody, "") == ([], 0)  # type: ignore[arg-type]


def _innermost(view: Callable[..., object]) -> Callable[..., object]:
    func: object = view
    while getattr(func, "__wrapped__", None) is not None:
        func = func.__wrapped__  # type: ignore[attr-defined]
    return func  # type: ignore[return-value]


def _below_sign_in(view: Callable[..., object]) -> Callable[..., object]:
    func: object = view
    while func is not None:
        if func.__code__.co_qualname.startswith("with_session"):  # type: ignore[attr-defined]
            return func  # type: ignore[return-value]
        func = getattr(func, "__wrapped__", None)
    raise AssertionError("with_session is no longer on the handler")


@pytest.fixture
def caller(monkeypatch: pytest.MonkeyPatch):
    def sign_in(identity=None) -> None:
        signed_in = AccountWithTenant(account=SimpleNamespace(id=ME), tenant_id=TENANT)  # type: ignore[arg-type]
        monkeypatch.setattr("controllers.console.wraps.current_account_with_tenant", lambda: signed_in)
        monkeypatch.setattr(portal_access_api, "current_account_with_tenant", lambda: signed_in)
        monkeypatch.setattr(portal_access_api.identities, "current", lambda: identity or make_identity())
        monkeypatch.setattr(portal_access_api.identities, "credentials_from", lambda _request: CREDS)
        monkeypatch.setattr(portal_access_api.guards, "client", FakeDirectory())

    return sign_in


class TestEndpoints:
    def test_directory_users_are_paged(self, caller):
        caller()
        handler = _innermost(portal_access_api.PortalAccessUsers.get)
        with Flask(__name__).test_request_context("/?page=1&size=5"):
            body, status = handler(portal_access_api.PortalAccessUsers())
        assert status == 200
        assert body == {
            "data": [{"id": "2002", "name": "李四", "user_name": "lisi"}],
            "total": 2,
            "page": 1,
            "size": 5,
        }

    def test_resources_then_batch_then_holdings(self, sqlite_session: Session, caller):
        dataset_id = make_dataset(sqlite_session, created_by=ME, name="合同库")
        sqlite_session.commit()
        caller()
        app = Flask(__name__)

        listing = _below_sign_in(portal_access_api.PortalAccessManagedResources.get)
        with app.test_request_context("/?kind=datasets"):
            body, status = listing(portal_access_api.PortalAccessManagedResources())
        assert status == 200
        assert [(i["kind"], i["id"], i["grants"]) for i in body["data"]] == [("datasets", dataset_id, [])]

        batch = _below_sign_in(portal_access_api.PortalAccessBatchGrants.post)
        payload = {
            "resources": [{"kind": "datasets", "id": dataset_id}],
            "grants": [{"subject_type": "user", "subject_id": "2002", "level": "edit"}],
        }
        with app.test_request_context(method="POST", json=payload):
            body, status = batch(portal_access_api.PortalAccessBatchGrants())
        assert status == 200
        assert body["results"][0]["ok"] is True
        assert body["results"][0]["kind"] == "datasets"

        holdings = _below_sign_in(portal_access_api.PortalAccessSubjectGrants.get)
        with app.test_request_context():
            body, status = holdings(portal_access_api.PortalAccessSubjectGrants(), subject_type="user", subject_id="2002")
        assert status == 200
        assert [(h["kind"], h["resource_name"], h["subject_name"], h["level"]) for h in body["data"]] == [
            ("datasets", "合同库", "李四", "edit")
        ]

    def test_bad_requests_are_400(self, caller):
        caller()
        app = Flask(__name__)
        listing = _below_sign_in(portal_access_api.PortalAccessManagedResources.get)
        with app.test_request_context("/?kind=tools"):
            _, status = listing(portal_access_api.PortalAccessManagedResources())
        assert status == 400
        batch = _below_sign_in(portal_access_api.PortalAccessBatchGrants.post)
        with app.test_request_context(method="POST", json={"resources": [{"kind": "datasets", "id": "x"}]}):
            _, status = batch(portal_access_api.PortalAccessBatchGrants())
        assert status == 400
