import { createApp } from 'vue'
import App from './App.vue'
import { createAppRouter } from './app/router'

async function boot() {
  if (import.meta.env.DEV && new URLSearchParams(window.location.search).get('demo') === '1') {
    const { enableDemo } = await import('../tests/fixtures/demo')
    enableDemo()
    document.body.dataset.demo = 'true'
  }
  const app = createApp(App)
  app.use(createAppRouter())
  app.mount('#app')
}

void boot()
