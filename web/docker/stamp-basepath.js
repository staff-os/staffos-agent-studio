// [staffos] Stamp the deployment's basePath into the build output at container start.
//
// Next.js bakes basePath into what it builds — the standalone server.js config, the route
// manifests, and every asset URL — so it cannot be read from the environment at runtime.
// Building the image with a real prefix would tie that image to one deployment; instead the
// image is built with the placeholder /__BASE_PATH__ and the value from .env is written in
// here. One image therefore serves both a plain root deployment (NEXT_PUBLIC_BASE_PATH unset)
// and a sub-path one behind an outer Nginx (NEXT_PUBLIC_BASE_PATH=/dify), with no rebuild.
//
// The file list is precomputed at build time (see the Dockerfile) so this does not have to
// scan the whole build output; entrypoint.sh runs it once per container.
const fs = require('node:fs')

const FILE_LIST = '/app/basepath-files.txt'
const TOKEN = '__BASE_PATH__'

const basePath = process.env.NEXT_PUBLIC_BASE_PATH || ''

if (basePath && !/^\/.*[^/]$/.test(basePath)) {
  console.error(
    `[stamp-basepath] NEXT_PUBLIC_BASE_PATH must start with "/" and not end with one, got: ${basePath}`,
  )
  process.exit(1)
}

// The token turns up at four escaping levels: JSON-encoded regexes carry a doubled
// backslash before the slash, JS regex literals a single one, plain paths none, and vinext's
// asset manifests drop the leading slash altogether. Each needs the value escaped to match.
const replacements = [
  [`\\\\/${TOKEN}`, basePath.replace(/\//g, '\\\\/')],
  [`\\/${TOKEN}`, basePath.replace(/\//g, '\\/')],
  [`/${TOKEN}`, basePath],
  [TOKEN, basePath],
]

const files = fs.readFileSync(FILE_LIST, 'utf8').split('\n').filter(Boolean)
let changed = 0

for (const file of files) {
  const before = fs.readFileSync(file, 'utf8')
  let after = before
  for (const [from, to] of replacements) after = after.split(from).join(to)
  if (after !== before) {
    fs.writeFileSync(file, after)
    changed += 1
  }
}

process.stdout.write(
  `[stamp-basepath] basePath "${basePath || '/'}" written into ${changed} file(s)\n`,
)
