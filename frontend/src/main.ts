import { createApp } from 'vue'
import { VueQueryPlugin, QueryClient } from '@tanstack/vue-query'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import './styles/theme.css'

import App from './App.vue'
import router from './router'
import { installQueryErrorToast } from './stores/api'

const app = createApp(App)
const queryClient = new QueryClient()
installQueryErrorToast(queryClient)
app.use(VueQueryPlugin, { queryClient })
app.use(ElementPlus, { locale: zhCn })
app.use(router)
app.mount('#app')
