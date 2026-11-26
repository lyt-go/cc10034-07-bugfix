import { createRouter, createWebHistory } from 'vue-router'

import DeployView from '@/views/DeployView.vue'
import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

// 策略下发有独立的节点覆盖单/归属核对链路，使用专用页面；其余模块继续走共享工作台。
// 静态路径必须排在动态 /:moduleKey 之前，否则会被动态路由抢先匹配。
const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    {
      path: '/deploy_policy',
      name: 'deploy-policy',
      component: DeployView,
    },
    {
      path: '/:moduleKey',
      name: 'module',
      component: WorkbenchView,
      props: true,
    },
  ],
})

export default router
