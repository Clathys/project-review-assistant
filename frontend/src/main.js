import { createApp } from 'vue'
import {
  ElAlert, ElButton, ElDialog, ElEmpty, ElInput, ElOption, ElProgress, ElSelect, ElTabPane, ElTabs, ElTag,
} from 'element-plus'
import 'element-plus/dist/index.css'
import App from './App.vue'
import './styles.css'

const app = createApp(App)
for (const component of [ElAlert, ElButton, ElDialog, ElEmpty, ElInput, ElOption,
  ElProgress, ElSelect, ElTabPane, ElTabs, ElTag]) {
  app.component(component.name, component)
}
app.mount('#app')
