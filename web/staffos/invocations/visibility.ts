import { resourceMigrationVisible } from '../migration/visibility'

/**
 * [staffos] Whether to list the invocation log in the main navigation, for the route table,
 * which cannot call hooks.
 *
 * The same rule as the audit log, read the same way: workspace owners and administrators, and
 * "unknown" counts as yes until the workspace summary answers. The page and the server both
 * check again (`api/controllers/staffos/invocations_api.py`).
 */

export const INVOCATION_LOG_PATH = '/invocations'

export const invocationLogVisible = (): boolean => resourceMigrationVisible()
