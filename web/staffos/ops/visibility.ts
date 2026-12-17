import { resourceMigrationVisible } from '../migration/visibility'

/**
 * [staffos] Whether to list the operations overview in the main navigation.
 *
 * The same rule as resource migration -- workspace owners and admins, read synchronously from
 * the query cache because the route table cannot call hooks -- so it is that function rather than
 * a copy of it. The page and every endpoint behind it check the role again.
 */

export const OPS_PATH = '/ops'

export const opsVisible = (): boolean => resourceMigrationVisible()
