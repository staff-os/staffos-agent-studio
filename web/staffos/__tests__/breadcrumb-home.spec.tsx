import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vite-plus/test'
import { AppDetailTop } from '@/app/components/app-sidebar/app-detail-top'
import { seedCurrentWorkspaceQuery } from '@/test/console/current-workspace'
import { QueryClientTestProvider } from '@/test/console/query-provider'
import { createTestQueryClient } from '@/test/query-client'

/**
 * The attribute the `<head>` probe writes, and only when the deployment opted in -- so setting it
 * by hand stands for both halves: an enterprise build, inside somebody else's frame.
 */
const pretendToBeFramed = () => {
  document.documentElement.setAttribute('data-staffos-embedded', '')
}

/**
 * The studio link beside the house reads the current workspace, which is a query. Seeded, so the
 * render never asks the network -- left to itself the request goes out a few ticks later, and on a
 * busy machine lands inside the test and trips the setup's unexpected-fetch guard.
 */
const renderTop = () => {
  const queryClient = createTestQueryClient()
  seedCurrentWorkspaceQuery(queryClient)
  return render(
    <QueryClientTestProvider queryClient={queryClient}>
      <AppDetailTop />
    </QueryClientTestProvider>,
  )
}

const homeControl = () => screen.getByRole('link', { name: 'navigation.mainNav.home' })

describe('breadcrumb home target', () => {
  afterEach(() => {
    document.documentElement.removeAttribute('data-staffos-embedded')
  })

  it('is the overview page on a build nothing frames', () => {
    renderTop()

    expect(homeControl()).toHaveAttribute('href', '/')
  })

  it('is the section the host menu opened once a page frames the console', () => {
    pretendToBeFramed()

    renderTop()

    // Not `/`: the host drives this frame by its `src`, which still reads as the apps URL, so a
    // document that walks off to the overview is one its 应用管理 entry can no longer reload.
    expect(homeControl()).toHaveAttribute('href', '/apps')
  })
})
