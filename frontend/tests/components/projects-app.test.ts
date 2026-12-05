import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import ProjectsApp from '../../src/features/projects/ProjectsApp.vue'

const wrappers: VueWrapper[] = []
const snapshot = () => ({
  projects: [{ id: 'project-1', name: 'Project one', description: '', revision: 1 }],
  repositories: [{ id: 'repo-1', project_id: 'project-1', name: 'Repository one' }],
  devices: [{ id: 'device-1', name: 'Mac', online: true, revoked_at: null }],
  workspaces: [{
    id: 'workspace-1', repository_id: 'repo-1', device_id: 'device-1', path: '/work/repo',
    snapshot: { head: 'a'.repeat(40), branch: 'main', dirty: true, observed_at: 1_700_000_000 },
  }],
  jobs: [],
})

afterEach(() => {
  wrappers.splice(0).forEach(wrapper => wrapper.unmount())
  vi.unstubAllGlobals()
  window.history.replaceState({}, '', '/')
})

function button(wrapper: VueWrapper, name: string) {
  const result = wrapper.findAll('button').find(item => item.text() === name)
  if (!result) throw new Error('Missing button: ' + name)
  return result
}

function setup(fetcher: ReturnType<typeof vi.fn<typeof fetch>>) {
  window.history.replaceState({}, '', '/projects/')
  vi.stubGlobal('fetch', fetcher)
  const wrapper = mount(ProjectsApp)
  wrappers.push(wrapper)
  return wrapper
}

function requestPath(url: RequestInfo | URL) {
  return new URL(String(url), window.location.origin).pathname.replace('/projects/api/v1/', '')
}

function jobWrites(fetcher: ReturnType<typeof vi.fn<typeof fetch>>) {
  return fetcher.mock.calls.filter(([url, options]) => requestPath(url) === 'jobs' && options?.method === 'POST')
    .map(([, options]) => JSON.parse(String(options?.body)))
}

describe('Git projects workflow', () => {
  it('requires explicit administrator login and uses the app session for subsequent reads', async () => {
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, options) => {
      const path = requestPath(url)
      if (path === 'gateway-session') {
        return Response.json({ data: { authenticated: options?.method === 'POST' } })
      }
      if (path === 'state') return Response.json({ data: snapshot() })
      throw new Error('Unexpected request: ' + path)
    })
    const wrapper = setup(fetcher)
    await flushPromises()
    expect(wrapper.text()).toContain('连接你的项目')
    expect(fetcher.mock.calls).toHaveLength(1)
    expect(fetcher.mock.calls[0]?.[1]?.method).toBe('GET')

    await wrapper.get('input[type="password"]').setValue('explicit-project-admin')
    await wrapper.get('.login-panel form').trigger('submit')
    await flushPromises()

    const login = fetcher.mock.calls.find(([url, options]) => requestPath(url) === 'gateway-session' && options?.method === 'POST')!
    expect(login[1]?.headers).toMatchObject({ Authorization: 'Bearer explicit-project-admin' })
    const read = fetcher.mock.calls.find(([url]) => requestPath(url) === 'state')!
    expect(read[1]?.credentials).toBe('same-origin')
    expect(read[1]?.headers).not.toHaveProperty('Authorization')
    expect(wrapper.text()).toContain('Project one')
    expect(wrapper.text()).not.toContain('explicit-project-admin')
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
  })

  it('requires a completed preview and refreshes an older preview job outside the state window', async () => {
    const expected = { head: 'a'.repeat(40), index: 'index-hash', paths: ['note.txt'], files: { 'note.txt': 'file-hash' } }
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, options) => {
      const path = requestPath(url)
      if (path === 'gateway-session') return Response.json({ data: { authenticated: true } })
      if (path === 'state') return Response.json({ data: snapshot() })
      if (path === 'jobs' && options?.method === 'POST') {
        const body = JSON.parse(String(options.body))
        return Response.json({ data: { id: body.operation === 'preview' ? 'old-preview' : 'commit-1', operation: body.operation, status: 'queued' } })
      }
      if (path === 'jobs/old-preview') return Response.json({ data: {
        id: 'old-preview', operation: 'preview', status: 'succeeded',
        result: { diff: '+ selected content', expected_state: expected },
      } })
      if (path === 'jobs/commit-1') return Response.json({ data: { id: 'commit-1', operation: 'commit', status: 'queued' } })
      throw new Error('Unexpected request: ' + path)
    })
    const wrapper = setup(fetcher)
    await flushPromises()
    await button(wrapper, '提交').trigger('click')
    const fields = wrapper.findAll('.modal textarea')
    await fields[0]!.setValue('note.txt')
    await fields[1]!.setValue('Selected change')
    expect(button(wrapper, '确认提交').attributes('disabled')).toBeDefined()
    await button(wrapper, '确认提交').trigger('click')
    expect(jobWrites(fetcher)).toHaveLength(0)

    await button(wrapper, '预览本次提交').trigger('click')
    await flushPromises()
    expect(fetcher.mock.calls.some(([url]) => requestPath(url) === 'jobs/old-preview')).toBe(true)
    expect(wrapper.get('.diff-preview').text()).toContain('+ selected content')
    expect(button(wrapper, '确认提交').attributes('disabled')).toBeUndefined()
    await wrapper.get('.modal form').trigger('submit')
    await flushPromises()
    const writes = jobWrites(fetcher)
    expect(writes.map(item => item.operation)).toEqual(['preview', 'commit'])
    expect(writes[1]).toMatchObject({
      workspace_id: 'workspace-1', parameters: { paths: ['note.txt'], message: 'Selected change' },
      expected_state: expected,
    })
  })

  it('invalidates the preview when the selected file list changes', async () => {
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url) => {
      const path = requestPath(url)
      if (path === 'gateway-session') return Response.json({ data: { authenticated: true } })
      if (path === 'state') return Response.json({ data: snapshot() })
      if (path === 'jobs') return Response.json({ data: { id: 'preview-1', operation: 'preview', status: 'queued' } })
      if (path === 'jobs/preview-1') return Response.json({ data: {
        id: 'preview-1', operation: 'preview', status: 'succeeded',
        result: { diff: '+ content', expected_state: { paths: ['note.txt'] } },
      } })
      throw new Error('Unexpected request: ' + path)
    })
    const wrapper = setup(fetcher)
    await flushPromises()
    await button(wrapper, '提交').trigger('click')
    await wrapper.get('.modal textarea').setValue('note.txt')
    await button(wrapper, '预览本次提交').trigger('click')
    await flushPromises()
    expect(button(wrapper, '确认提交').attributes('disabled')).toBeUndefined()
    await wrapper.get('.modal textarea').setValue('other.txt')
    expect(button(wrapper, '确认提交').attributes('disabled')).toBeDefined()
    expect(wrapper.find('.diff-preview').exists()).toBe(false)
  })

  it('uses a full push ref and reuses the idempotency key after a lost job response', async () => {
    let attempts = 0
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (url, options) => {
      const path = requestPath(url)
      if (path === 'gateway-session') return Response.json({ data: { authenticated: true } })
      if (path === 'state') return Response.json({ data: snapshot() })
      if (path === 'jobs' && options?.method === 'POST') {
        attempts += 1
        if (attempts === 1) throw new TypeError('Lost response')
        return Response.json({ data: { id: 'push-1', operation: 'push', status: 'queued' } })
      }
      if (path === 'jobs/push-1') return Response.json({ data: { id: 'push-1', operation: 'push', status: 'queued' } })
      throw new Error('Unexpected request: ' + path)
    })
    const wrapper = setup(fetcher)
    await flushPromises()
    await button(wrapper, '推送').trigger('click')
    const inputs = wrapper.findAll<HTMLInputElement>('.modal input')
    expect(inputs.map(input => input.element.value)).toEqual(['origin', 'main', 'refs/heads/main'])
    await wrapper.get('.modal form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('Lost response')
    expect(wrapper.find('.modal').exists()).toBe(true)
    await wrapper.get('.modal form').trigger('submit')
    await flushPromises()

    const writes = jobWrites(fetcher)
    expect(writes).toHaveLength(2)
    expect(writes[0].idempotency_key).toBeTruthy()
    expect(writes[1]).toEqual(writes[0])
    expect(writes[0].parameters).toEqual({ remote: 'origin', local_ref: 'main', remote_ref: 'refs/heads/main' })
    expect(wrapper.find('.modal').exists()).toBe(false)
  })
})
