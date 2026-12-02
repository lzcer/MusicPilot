/// <reference lib="webworker" />

import { clientsClaim, setCacheNameDetails } from 'workbox-core'
import { cleanupOutdatedCaches, matchPrecache, precacheAndRoute } from 'workbox-precaching'
import type { PrecacheEntry } from 'workbox-precaching'
import { registerRoute } from 'workbox-routing'

declare const self: ServiceWorkerGlobalScope & { __WB_MANIFEST: PrecacheEntry[] }

setCacheNameDetails({ prefix: 'musicpilot' })
clientsClaim()
cleanupOutdatedCaches()

self.addEventListener('message', (event) => {
  if (event.data?.type === 'SKIP_WAITING') event.waitUntil(self.skipWaiting())
  if (event.data?.type === 'GET_BUILD_ID') event.ports[0]?.postMessage(__APP_BUILD_ID__)
})

const offlinePage = '/index.html'

registerRoute(
  ({ request, sameOrigin, url }) =>
    sameOrigin &&
    request.mode === 'navigate' &&
    !/^\/(?:api|assets)(?:\/|$)/.test(url.pathname) &&
    (url.pathname === offlinePage || !/\/[^/]+\.[^/]+$/.test(url.pathname)),
  async ({ request }) => {
    const cachedPage = await matchPrecache(offlinePage)
    const etag = cachedPage?.headers.get('etag')
    const headers = new Headers(request.headers)
    if (etag) headers.set('If-None-Match', etag)
    try {
      const response = await fetch(request, { cache: 'no-store', headers })
      return response.status === 304 && cachedPage ? cachedPage : response
    } catch {
      return cachedPage ?? Response.error()
    }
  }
)

precacheAndRoute(self.__WB_MANIFEST)
