import { keepPreviousData, queryOptions } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- see the note on `get` below
import { del, get, post, request } from '@/service/base'
import { getRequestErrorMessage } from '@/service/http-error'

/**
 * [staffos] Client for `api/controllers/staffos/migration_api.py`.
 *
 * Same reasoning as `staffos/managed/api.ts`: `service/base` rather than `consoleQuery`, because the
 * generated contracts come from upstream's OpenAPI schema and enterprise routes are absent from it.
 * The types below are hand-written and are the contract; `api/tests/unit_tests/staffos/migration/`
 * holds the server to it.
 */

export type ResourceType =
  | 'app'
  | 'agent'
  | 'skill'
  | 'workflow_tool'
  | 'api_tool'
  | 'mcp'
  | 'tool_credential'
  | 'model_credential'
  | 'dataset'
export type ExportVersion = 'published' | 'draft'
export type Strategy = 'create' | 'overwrite' | 'copy' | 'skip' | 'auto'
export type TaskKind = 'export' | 'import'
export type TaskStatus =
  | 'pending'
  | 'analyzed'
  | 'running'
  | 'succeeded'
  | 'partial'
  | 'failed'
  | 'cancelled'
export type LogLevel = 'info' | 'warning' | 'error'

type IconFields = {
  icon_type?: string | null
  icon?: string | null
  icon_background?: string | null
}

export type TreeApp = IconFields & {
  key: string
  id: string
  name: string
  mode: string
  description: string
  published: boolean
  updated_at: number | null
}
export type TreeAgent = IconFields & {
  key: string
  id: string
  app_id: string
  name: string
  description: string
  role: string
  published: boolean
  updated_at: number | null
}
export type TreeSkill = {
  key: string
  id: string
  name: string
  skill_name: string
  description: string
  icon: string
  published: boolean
  updated_at: number | null
}
export type ResourceTree = { apps: TreeApp[]; agents: TreeAgent[]; skills: TreeSkill[] }

export type ResolvedResource = {
  key: string
  type: ResourceType
  id: string
  name: string
  published: boolean
  selected: boolean
  depends_on: string[]
  required_by: string[]
  warnings: string[]
  meta: Record<string, unknown>
}
export type ExternalRef = { id: string; name: string; referenced_by: string[] }
export type Resolution = {
  selected: string[]
  resources: ResolvedResource[]
  missing: { key: string; referenced_by: string[] }[]
  datasets: ExternalRef[]
  mcp_providers: ExternalRef[]
}

export type PlanMatch = {
  by: 'lineage' | 'id' | 'name' | 'provider'
  target_id: string
  target_name: string
  updated_at: number | null
  incompatible: string | null
}
export type PlanResource = {
  key: string
  type: ResourceType
  id: string
  name: string
  selected: boolean
  published: boolean
  depends_on: string[]
  required_by: string[]
  meta: { mode?: string | null }
  status: 'new' | 'matched' | 'conflict'
  match: PlanMatch | null
  allowed: Strategy[]
  suggested: Strategy
  notes: string[]
  /**
   * What may be typed in for this resource at import: an MCP server's URL and header values, or
   * the secret fields of a model credential or custom tool the package lacks. ``{}`` when nothing.
   */
  inputs?: ResourceInputs
}

/** Whether ``inputs`` asks for anything at all; the plan sends ``{}`` for most resources. */
export function hasInputs(inputs: ResourceInputs | undefined): inputs is ResourceInputs {
  return Boolean(inputs?.server_url || inputs?.headers?.length || inputs?.credentials?.length)
}
export type ResourceInputs = {
  server_url?: 'required' | 'optional'
  headers?: string[]
  credentials?: string[]
}
export type ResourceSettings = {
  server_url?: string
  headers?: Record<string, string>
  credentials?: Record<string, string>
}
export type PlanDataset = ExternalRef & {
  target_id: string | null
  target_name: string | null
  by: 'id' | 'name' | null
}
export type PluginDependency = {
  type: string
  value: Record<string, string | null | undefined>
}
export type ImportPlan = {
  package: {
    source: {
      tenant_id: string
      tenant_name: string
      exported_by: string
      exported_at: string
      console_url: string
      app_version: string
    }
    options: { version: ExportVersion; include_secrets: boolean; include_datasets?: boolean }
    resource_count: number
    file_count: number
  }
  resources: PlanResource[]
  datasets: PlanDataset[]
  mcp_providers: ExternalRef[]
  plugins: { checked: boolean; missing: PluginDependency[] }
  warnings: string[]
}

export type ImportResult = {
  key: string
  type: ResourceType
  name: string
  action: 'created' | 'overwritten' | 'copied' | 'skipped' | 'failed'
  target_id: string | null
  target_name: string | null
  message: string
}

export type TaskCounts = Partial<
  Record<
    'total' | 'created' | 'overwritten' | 'copied' | 'skipped' | 'failed' | 'exported' | 'files',
    number
  >
>

export type MigrationTask = {
  id: string
  kind: TaskKind
  status: TaskStatus
  title: string
  created_by: string | null
  created_by_name: string
  progress: number
  package_name: string | null
  package_size: number | null
  has_package: boolean
  has_backup: boolean
  backup_size: number | null
  error: string | null
  counts: TaskCounts | null
  created_at: number | null
  started_at: number | null
  finished_at: number | null
}
export type MigrationTaskDetail = MigrationTask & {
  options: Record<string, unknown>
  plan: Partial<ImportPlan> & Partial<Resolution>
  summary: {
    counts?: TaskCounts
    results?: ImportResult[]
    resources?: { key: string; type: ResourceType; name: string; selected: boolean }[]
    failed?: string[]
  }
}
export type TaskPage = {
  data: MigrationTask[]
  total: number
  page: number
  limit: number
  has_more: boolean
}
export type TaskLogLine = {
  seq: number
  level: LogLevel
  message: string
  resource_key: string | null
  created_at: number | null
}
export type TaskLogPage = {
  data: TaskLogLine[]
  status: TaskStatus
  progress: number
  last_seq: number
  has_more: boolean
}

export const FINISHED_STATUSES: readonly TaskStatus[] = [
  'succeeded',
  'partial',
  'failed',
  'cancelled',
]
export const isTaskActive = (status: TaskStatus) => status === 'pending' || status === 'running'

const BASE = '/staffos/migration'

export const migrationKeys = {
  all: ['staffos', 'migration'] as const,
  tree: (version: ExportVersion) => ['staffos', 'migration', 'tree', version] as const,
  resolve: (version: ExportVersion, keys: readonly string[], includeDatasets: boolean) =>
    ['staffos', 'migration', 'resolve', version, includeDatasets, [...keys].sort()] as const,
  tasks: (kind: TaskKind | 'all', page: number) =>
    ['staffos', 'migration', 'tasks', kind, page] as const,
  task: (taskId: string) => ['staffos', 'migration', 'task', taskId] as const,
}

export const resourceTreeQueryOptions = (version: ExportVersion) =>
  queryOptions({
    queryKey: migrationKeys.tree(version),
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    queryFn: () => get<ResourceTree>(`${BASE}/resources?version=${version}`),
    staleTime: 0,
    retry: false,
  })

export const resolutionQueryOptions = (
  version: ExportVersion,
  keys: readonly string[],
  includeDatasets: boolean,
) =>
  queryOptions({
    queryKey: migrationKeys.resolve(version, keys, includeDatasets),
    queryFn: () =>
      // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
      post<Resolution>(
        `${BASE}/resolve`,
        { body: { keys: [...keys], version, include_datasets: includeDatasets } },
      ),
    enabled: keys.length > 0,
    placeholderData: keepPreviousData,
    retry: false,
  })

export const tasksQueryOptions = (kind: TaskKind | 'all', page: number) =>
  queryOptions({
    queryKey: migrationKeys.tasks(kind, page),
    queryFn: () =>
      // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
      get<TaskPage>(
        `${BASE}/tasks?page=${page}&limit=20${kind === 'all' ? '' : `&kind=${kind}`}`,
        {},
      ),
    placeholderData: keepPreviousData,
    // Followed while anything on the page is still running; idle otherwise.
    refetchInterval: (query) =>
      query.state.data?.data.some((task) => isTaskActive(task.status)) ? 3000 : false,
    retry: false,
  })

export const taskQueryOptions = (taskId: string) =>
  queryOptions({
    queryKey: migrationKeys.task(taskId),
    // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
    queryFn: () => get<MigrationTaskDetail>(`${BASE}/tasks/${taskId}`),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status && isTaskActive(status) ? 2000 : false
    },
    retry: false,
  })

export const fetchTaskLogs = (taskId: string, after: number) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  get<TaskLogPage>(`${BASE}/tasks/${taskId}/logs?after=${after}&limit=500`)

export const createExport = (body: {
  keys: string[]
  version: ExportVersion
  include_secrets: boolean
  include_datasets: boolean
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
}) => post<MigrationTaskDetail>(`${BASE}/exports`, { body })

export const confirmImport = (
  taskId: string,
  body: {
    strategies: Record<string, Strategy>
    publish: boolean
    confirm_overwrite: boolean
    settings: Record<string, ResourceSettings>
  },
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
) => post<MigrationTaskDetail>(`${BASE}/imports/${taskId}/confirm`, { body })

export const cancelImport = (taskId: string) =>
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  post<MigrationTask>(`${BASE}/imports/${taskId}/cancel`)

// oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
export const deleteTask = (taskId: string) => del<{ result: string }>(`${BASE}/tasks/${taskId}`)

/** 通过控制台传输上传资源包，并保留大文件进度。 */
export const uploadPackage = (file: File, onProgress: (percent: number) => void) => {
  const body = new FormData()
  body.append('file', file)
  return request<MigrationTaskDetail>(`${BASE}/imports`, { body, method: 'POST' }, {
    onUploadProgress: ({ total, loaded }) => {
      if (total) onProgress(Math.round((loaded / total) * 100))
    },
  })
}

export const uploadErrorMessage = (error: unknown): string | null =>
  getRequestErrorMessage(error) ?? null

export async function downloadTaskFile(
  taskId: string,
  which: 'package' | 'backup',
  filename: string,
) {
  // oxlint-disable-next-line typescript/no-deprecated -- enterprise route, no generated contract
  const response = await get<Response>(
    `${BASE}/tasks/${taskId}/download?file=${which}`,
    {},
    { needAllResponseContent: true },
  )
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  URL.revokeObjectURL(url)
}
