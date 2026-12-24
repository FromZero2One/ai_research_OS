import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/screener' },
    { path: '/market', name: 'market', component: () => import('@/views/Market.vue'), meta: { title: '行情中心' } },
    { path: '/screener', name: 'screener', component: () => import('@/views/Screener.vue'), meta: { title: '价值推荐清单' } },
    { path: '/screener/runs/:runId/report', name: 'screener-report', component: () => import('@/views/ScreenerReport.vue'), meta: { title: '推荐报告' } },
    { path: '/screener/runs/:runId', name: 'screener-run-detail', component: () => import('@/views/ScreenerRunDetail.vue'), meta: { title: '候选明细' } },
    { path: '/collect', name: 'collect', component: () => import('@/views/Collect.vue'), meta: { title: '数据采集' } },
    { path: '/system', name: 'system', component: () => import('@/views/System.vue'), meta: { title: '系统状态' } },
    {
      path: '/:pathMatch(.*)*',
      name: 'not-found',
      component: () => import('@/views/NotFound.vue'),
      meta: { title: '页面不存在' },
    },
  ],
})

router.afterEach((to) => {
  const title = typeof to.meta.title === 'string' ? to.meta.title : ''
  document.title = title ? `${title} · AI 投研系统` : 'AI 投研系统'
})

export default router
