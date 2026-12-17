import { resourceMigrationVisible } from '../migration/visibility'

/**
 * [staffos] Whether to list the audit log in the main navigation, for the route table, which
 * cannot call hooks.
 *
 * The same rule as resource migration, read the same way: workspace owners and administrators,
 * and "unknown" counts as yes until the workspace summary answers. The page and the server both
 * check again (`api/controllers/staffos/audit_api.py`).
 */

export const AUDIT_LOG_PATH = '/audit-logs'

export const auditLogVisible = (): boolean => resourceMigrationVisible()
