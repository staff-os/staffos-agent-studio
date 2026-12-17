import { afterEach, describe, expect, it } from 'vite-plus/test'
import {
  EMBED_HIDE_STYLE,
  EMBED_PROBE_SCRIPT,
  embeddedConsoleEnabled,
  embeddedKeepMainNav,
  hostOwnedNavProps,
  hostOwnedProps,
  markIfEmbedded,
} from '../embedded'

/** Flags are read off <body>, the same attributes `getDatasetMap()` writes. */
const setEnterpriseMode = (enabled: boolean) => {
  document.documentElement.dataset.enterpriseMode = String(enabled)
}

const runProbe = markIfEmbedded

/** `window.top` is a replaceable accessor, so the original has to be put back afterwards. */
const topDescriptor = Object.getOwnPropertyDescriptor(window, 'top')!

const pretendTopIs = (value: PropertyDescriptor) => {
  Object.defineProperty(window, 'top', { configurable: true, ...value })
}

const pretendToBeFramed = () => pretendTopIs({ value: {} })

describe('embedded console', () => {
  afterEach(() => {
    delete document.documentElement.dataset.enterpriseMode
    delete document.documentElement.dataset.enterpriseEmbeddedConsole
    delete document.documentElement.dataset.enterpriseEmbeddedKeepNav
    delete document.documentElement.dataset.staffosPortalBridge
    document.documentElement.removeAttribute('data-staffos-embedded')
    document.head.querySelectorAll('style[data-test="embed"]').forEach((node) => node.remove())
    Object.defineProperty(window, 'top', topDescriptor)
  })

  describe('the flag', () => {
    it('is off on an unconfigured build, so upstream markup is untouched', () => {
      expect(embeddedConsoleEnabled()).toBe(false)
      expect(hostOwnedProps()).toEqual({})
    })

    it('follows the enterprise switch without being named', () => {
      setEnterpriseMode(true)

      expect(embeddedConsoleEnabled()).toBe(true)
      expect(hostOwnedProps()).toEqual({ 'data-staffos-host-owned': '' })
    })

    it('lets a deployment keep its own navigation without leaving enterprise mode', () => {
      setEnterpriseMode(true)
      document.documentElement.dataset.enterpriseEmbeddedConsole = 'false'

      expect(hostOwnedProps()).toEqual({})
    })

    it('keeps left main nav in StaffOS portal mode while still marking editor account footers', () => {
      setEnterpriseMode(true)
      document.documentElement.dataset.staffosPortalBridge = 'true'

      expect(embeddedKeepMainNav()).toBe(true)
      expect(hostOwnedNavProps()).toEqual({})
      expect(hostOwnedProps()).toEqual({ 'data-staffos-host-owned': '' })

      // Explicit override wins over StaffOS default.
      document.documentElement.dataset.enterpriseEmbeddedKeepNav = 'false'
      expect(embeddedKeepMainNav()).toBe(false)
      expect(hostOwnedNavProps()).toEqual({ 'data-staffos-host-owned': '' })
    })
  })

  describe('the script that ships it', () => {
    it('is the probe itself, and carries nothing this module has to still exist for', () => {
      expect(EMBED_PROBE_SCRIPT).toBe(`(${markIfEmbedded.toString()})()`)
      expect(EMBED_PROBE_SCRIPT).toContain('data-staffos-embedded')
    })

    it('marks the document the rule below is written against', () => {
      // The one thing the two halves have to agree on, and each spells out for itself.
      expect(EMBED_HIDE_STYLE).toContain('data-staffos-embedded')
    })
  })

  describe('the probe', () => {
    it('leaves a console somebody opened directly unmarked', () => {
      runProbe()

      expect(document.documentElement.hasAttribute('data-staffos-embedded')).toBe(false)
    })

    it('marks a console that is being framed', () => {
      pretendToBeFramed()

      runProbe()

      expect(document.documentElement.hasAttribute('data-staffos-embedded')).toBe(true)
    })

    it('puts the mark back when React strips the attributes off <html>', async () => {
      pretendToBeFramed()
      runProbe()

      // What react-dom does to a singleton it renders on the client instead of hydrating.
      const root = document.documentElement
      for (const attribute of [...root.attributes]) root.removeAttributeNode(attribute)
      await Promise.resolve()

      expect(root.hasAttribute('data-staffos-embedded')).toBe(true)
    })

    it('treats a window it cannot look out of as framed', () => {
      // A sandboxed frame with an opaque origin. Reading `top` throws rather than answering,
      // and anything that cannot see the top of the window is not the top of the window.
      pretendTopIs({
        get() {
          throw new Error('blocked a frame with origin "null"')
        },
      })

      runProbe()

      expect(document.documentElement.hasAttribute('data-staffos-embedded')).toBe(true)
    })
  })

  describe('the rule', () => {
    const render = () => {
      const style = document.createElement('style')
      style.dataset.test = 'embed'
      style.textContent = EMBED_HIDE_STYLE
      document.head.append(style)

      const nav = document.createElement('aside')
      nav.setAttribute('data-staffos-host-owned', '')
      document.body.append(nav)

      return nav
    }

    it('leaves the navigation alone when nothing framed the page', () => {
      const nav = render()

      expect(getComputedStyle(nav).display).not.toBe('none')
      nav.remove()
    })

    it('hides what the host provides once the probe has marked the page', () => {
      const nav = render()

      pretendToBeFramed()
      runProbe()

      expect(getComputedStyle(nav).display).toBe('none')
      nav.remove()
    })

    it('leaves everything the host does not provide visible', () => {
      render()
      const content = document.createElement('main')
      document.body.append(content)

      pretendToBeFramed()
      runProbe()

      expect(getComputedStyle(content).display).not.toBe('none')
      content.remove()
    })
  })
})
