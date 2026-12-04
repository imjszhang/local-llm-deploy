import { createRouter, createWebHashHistory } from 'vue-router'

export type WorkspaceId = 'home' | 'monitor' | 'chat' | 'mcp' | 'guide' | 'agents'

export function inferDefaultWorkspace(): WorkspaceId {
  const path = typeof location !== 'undefined' ? location.pathname : '/monitor/'
  if (path.startsWith('/mcp-hub')) return 'mcp'
  if (path.startsWith('/agents')) return 'agents'
  if (path.startsWith('/api/guide')) return 'guide'
  if (path === '/' || path === '/index.html') return 'home'
  return 'monitor'
}

export function createAppRouter() {
  return createRouter({
    history: createWebHashHistory(),
    routes: [
      {
        path: '/',
        redirect: () => ({ name: inferDefaultWorkspace() }),
      },
      { path: '/home', name: 'home', component: { render: () => null } },
      { path: '/monitor', name: 'monitor', component: { render: () => null } },
      { path: '/chat', name: 'chat', component: { render: () => null } },
      { path: '/mcp', name: 'mcp', component: { render: () => null } },
      { path: '/guide', name: 'guide', component: { render: () => null } },
      { path: '/agents', name: 'agents', component: { render: () => null } },
      { path: '/:pathMatch(.*)*', redirect: () => ({ name: inferDefaultWorkspace() }) },
    ],
  })
}
