import { createRouter, createWebHistory } from 'vue-router'
import { defineAsyncComponent, defineComponent, h, type Component } from 'vue'
import PageLoadState from '../components/PageLoadState.vue'

function page(title: string, loader: () => Promise<{ default: Component }>) {
  const content = defineAsyncComponent({
    loader,
    delay: 0,
    loadingComponent: defineComponent(() => () => h(PageLoadState, { title })),
    errorComponent: defineComponent(
      () => () => h(PageLoadState, { title, failed: true })
    )
  })
  return defineComponent({
    name: `${title}Route`,
    setup: () => () => h(content)
  })
}

const positions = new Map<string, { left: number; top: number }>()
const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/dashboard' },
    {
      path: '/dashboard',
      name: 'dashboard',
      component: page('仪表盘', () => import('../pages/DashboardPage.vue'))
    },
    {
      path: '/search',
      name: 'search',
      component: page('搜索', () => import('../pages/SearchPage.vue'))
    },
    {
      path: '/downloads',
      name: 'downloads',
      component: page('下载', () => import('../pages/DownloadsPage.vue'))
    },
    {
      path: '/media',
      name: 'media',
      component: page('整理', () => import('../pages/MediaPage.vue'))
    },
    {
      path: '/files',
      name: 'files',
      component: page('文件管理', () => import('../pages/FilesPage.vue'))
    },
    {
      path: '/discovery',
      name: 'discovery',
      component: page('发现', () => import('../pages/DiscoveryPage.vue'))
    },
    {
      path: '/music-library',
      name: 'musicLibrary',
      component: page('音乐库', () => import('../pages/MusicLibraryPage.vue'))
    },
    {
      path: '/playlists',
      name: 'playlists',
      component: page('歌单', () => import('../pages/PlaylistsPage.vue'))
    },
    {
      path: '/artists',
      name: 'artists',
      component: page('歌手库', () => import('../pages/ArtistsPage.vue'))
    },
    {
      path: '/sites',
      name: 'sites',
      component: page('站点', () => import('../pages/SitesPage.vue'))
    },
    {
      path: '/logs',
      name: 'logs',
      component: page('日志', () => import('../pages/LogsPage.vue'))
    },
    {
      path: '/settings',
      name: 'settings',
      component: page('设置', () => import('../pages/SettingsPage.vue'))
    },
    { path: '/:pathMatch(.*)*', redirect: '/dashboard' }
  ],
  scrollBehavior(to, _from, savedPosition) {
    return savedPosition ?? positions.get(to.path) ?? { left: 0, top: 0 }
  }
})

router.beforeEach((_to, from) => {
  positions.set(from.path, { left: window.scrollX, top: window.scrollY })
})

router.onError((error) => {
  console.error('页面加载失败', error)
  window.dispatchEvent(new CustomEvent('musicpilot:route-error'))
})

export default router
