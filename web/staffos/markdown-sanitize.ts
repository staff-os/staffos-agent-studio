import { defaultRehypePlugins } from 'streamdown'

type SanitizeSchema = { strip?: string[] }

/**
 * [staffos] Make rendered markdown discard `<style>` subtrees rather than unwrapping them.
 *
 * An LLM answering in HTML usually leads with a `<style>` block carrying its table rules, because the
 * inline `style` *attribute* only survives sanitising when `ALLOW_INLINE_STYLES` is set.
 * `hast-util-sanitize` handles a disallowed tag by dropping the tag and keeping its children, so the
 * stylesheet itself arrived on screen as a paragraph above the table it was meant to style.
 * `<script>` never shows this because upstream lists it in the schema's `strip`, the one branch that
 * discards the subtree along with the tag.
 *
 * Applied by appending to streamdown's default schema rather than by editing the renderer:
 * `streamdown-wrapper.tsx` builds its schema by spreading that default, and a spread copies `strip`
 * as a reference, so this is the array it sanitises with -- which also means load order cannot
 * matter. That file imports this module for the side effect; it already pulls in `streamdown`,
 * whereas a global entry point such as `instrumentation-client.ts` would put the library into every
 * page's initial bundle.
 *
 * Does not reach `markdown-with-directive/` (in-site messages), which leaks the same way through a
 * different mechanism: it runs the string past DOMPurify with `ALLOWED_TAGS: []` first, and
 * DOMPurify's default `KEEP_CONTENT` drops the tag while keeping its text, so no element is left to
 * strip by the time the rehype pipeline runs.
 *
 * Retirement: upstream has not fixed this as of 1.17.1, and its own `disallowedElements: ['style']`
 * does not either -- that filters at the JSX stage, by which point the element is gone. Once upstream
 * ships `style` in `strip`, the push below is a no-op and this file plus its import can go.
 * `__tests__/markdown-sanitize.spec.tsx` fails if the shared array stops being reachable or if the
 * import is dropped, which are the two ways this comes back silently.
 */
const STRIPPED_TAG = 'style'

const [, schema] = defaultRehypePlugins.sanitize as [unknown, SanitizeSchema]

if (Array.isArray(schema?.strip) && !schema.strip.includes(STRIPPED_TAG)) {
  schema.strip.push(STRIPPED_TAG)
}
