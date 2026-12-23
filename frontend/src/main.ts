import { createApp } from 'vue'
import { VueQueryPlugin, QueryClient } from '@tanstack/vue-query'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import './styles/theme.css'

import App from './App.vue'
import router from './router'
import { installQueryErrorToast } from './stores/api'

const app = createApp(App)
const queryClient = new QueryClient()
installQueryErrorToast(queryClient)
app.use(VueQueryPlugin, { queryClient })
app.use(ElementPlus)
app.use(router)
app.mount('#app')
