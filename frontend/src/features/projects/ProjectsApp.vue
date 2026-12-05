<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import {
  GitBranch,
  FolderGit2,
  RefreshCw,
  Plus,
  Monitor,
  ArrowUpRight,
  LogOut,
  Settings,
  Clock,
  CheckCircle2,
  AlertCircle,
} from "lucide-vue-next";

// Server rows include operation-specific result payloads.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Row = Record<string, any>;
interface State {
  projects: Row[];
  repositories: Row[];
  devices: Row[];
  workspaces: Row[];
  jobs: Row[];
  hosting?: Record<string, Row>;
  truncated?: Row;
}
const state = ref<State>({
  projects: [],
  repositories: [],
  devices: [],
  workspaces: [],
  jobs: [],
});
const authenticated = ref(false);
const loading = ref(false);
const busy = ref(false);
const error = ref("");
const password = ref("");
const selected = ref("");
const tab = ref("workspaces");
const modal = ref("");
const form = ref<Row>({});
const pairing = ref<Row | null>(null);
const focused = ref<Row | null>(null);
const preview = ref<Row | null>(null);
const operationWorkspace = ref<Row | null>(null);
const pendingPreview = ref("");
const lastUpdated = ref("");
let timer: ReturnType<typeof setInterval> | undefined;
let disposed = false;
// Keep the same key after a lost response so retrying cannot repeat a write.
const pendingRequests = new Map<string, string>();
const modalNames: Record<string, string> = {
  project: "新建项目",
  editProject: "编辑项目",
  repository: "关联仓库",
  register: "登记已有目录",
};
const gatewayOrigin = location.origin;
const apiBase = new URL(
  "api/v1/",
  location.href.endsWith("/") ? location.href : location.href + "/",
);
const project = computed(() =>
  state.value.projects.find((item) => item.id === selected.value),
);
const repositories = computed(() =>
  state.value.repositories.filter((item) => item.project_id === selected.value),
);
const repoIds = computed(
  () => new Set(repositories.value.map((item) => item.id)),
);
const workspaces = computed(() =>
  state.value.workspaces.filter((item) =>
    repoIds.value.has(item.repository_id),
  ),
);
const workspaceIds = computed(
  () => new Set(workspaces.value.map((item) => item.id)),
);
const jobs = computed(() =>
  state.value.jobs.filter(
    (item) =>
      workspaceIds.value.has(item.workspace_id) ||
      repoIds.value.has(item.repository_id),
  ),
);
const activeJobs = computed(
  () =>
    state.value.jobs.filter((item) =>
      ["queued", "leased", "running", "uncertain"].includes(item.status),
    ).length,
);

async function api(
  path: string,
  method = "GET",
  body?: unknown,
  credential?: string,
) {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-Gateway-App-Request": "1",
  };
  if (credential) headers.Authorization = `Bearer ${credential}`;
  const response = await fetch(new URL(path, apiBase), {
    method,
    headers,
    credentials: "same-origin",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const payload = await response.json();
  if (!response.ok) {
    if (response.status === 401) authenticated.value = false;
    throw new Error(
      typeof payload.error === "string"
        ? payload.error
        : payload.error?.message || `请求失败 (${response.status})`,
    );
  }
  return payload.data === undefined ? payload : payload.data;
}
async function refresh() {
  if (loading.value || !authenticated.value || disposed) return;
  loading.value = true;
  try {
    const next = await api("state");
    if (disposed) return;
    state.value = {
      projects: next.projects || [],
      repositories: next.repositories || [],
      devices: next.devices || [],
      workspaces: next.workspaces || [],
      jobs: next.jobs || [],
      hosting: next.hosting || {},
      truncated: next.truncated || {},
    };
    if (!selected.value && state.value.projects.length)
      selected.value = state.value.projects[0]!.id;
    if (focused.value)
      focused.value =
        state.value.jobs.find((item) => item.id === focused.value?.id) ||
        (await api(`jobs/${focused.value.id}`));
    if (pendingPreview.value) {
      const job =
        state.value.jobs.find((item) => item.id === pendingPreview.value) ||
        (await api(`jobs/${pendingPreview.value}`));
      if (job?.status === "succeeded") {
        preview.value = job.result;
        pendingPreview.value = "";
      } else if (job && ["failed", "uncertain"].includes(job.status)) {
        pendingPreview.value = "";
        error.value =
          job.error || job.result?.error || "预览未完成，请查看任务结果";
      }
    }
    lastUpdated.value = new Date().toLocaleTimeString();
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    loading.value = false;
  }
}
async function action(fn: () => Promise<void>) {
  busy.value = true;
  error.value = "";
  try {
    await fn();
    await refresh();
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    busy.value = false;
  }
}
async function login() {
  const credential = password.value;
  password.value = "";
  await action(async () => {
    await api("gateway-session", "POST", undefined, credential);
    authenticated.value = true;
  });
}
async function logout() {
  await action(async () => {
    await api("gateway-session", "DELETE");
    authenticated.value = false;
    state.value = {
      projects: [],
      repositories: [],
      devices: [],
      workspaces: [],
      jobs: [],
    };
  });
}
function open(kind: string, workspace?: Row) {
  modal.value = kind;
  operationWorkspace.value = workspace || null;
  preview.value = null;
  pendingPreview.value = "";
  form.value = {
    name: "",
    description: "",
    remote_url: "",
    create_hosted: true,
    device_id: state.value.devices.find((d) => !d.revoked_at)?.id || "",
    repository_id: repositories.value[0]?.id || "",
    path: "",
    paths: "",
    message: "",
    remote: "origin",
    local_ref: workspace?.snapshot?.branch || "HEAD",
    remote_ref: `refs/heads/${workspace?.snapshot?.branch || "main"}`,
    base: workspace?.snapshot?.head || "HEAD",
  };
  if (kind === "editProject" && project.value) {
    form.value = { ...project.value };
  }
}
function close() {
  modal.value = "";
  preview.value = null;
  pendingPreview.value = "";
}
function deviceName(id: string) {
  return state.value.devices.find((item) => item.id === id)?.name || id;
}
function repoName(id: string) {
  return state.value.repositories.find((item) => item.id === id)?.name || id;
}
function date(value: unknown) {
  if (!value) return "尚未观测";
  const d = new Date(
    typeof value === "number" && value < 1e12
      ? value * 1000
      : (value as string),
  );
  return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString();
}
function statusLabel(status: string) {
  return (
    (
      {
        queued: "等待设备",
        leased: "已领取",
        running: "执行中",
        succeeded: "已完成",
        failed: "失败",
        uncertain: "待核对",
        cancelled: "已取消",
      } as Record<string, string>
    )[status] || status
  );
}
function operationLabel(operation: string) {
  return (
    (
      {
        register: "登记工作区",
        create_repository: "创建托管仓库",
        status: "刷新状态",
        diff: "查看差异",
        preview: "提交预览",
        clone: "克隆仓库",
        branch: "创建分支",
        worktree: "创建工作树",
        commit: "提交",
        fetch: "获取远端",
        push: "推送",
        ff_update: "快进更新",
      } as Record<string, string>
    )[operation] || operation
  );
}
function files() {
  return String(form.value.paths || "")
    .split("\n")
    .map((path) => path.trim())
    .filter(Boolean);
}
async function submitJob(
  operation: string,
  workspace: Row | null,
  parameters: Row = {},
  expected?: Row,
) {
  const request = {
    operation,
    workspace_id: workspace?.id,
    repository_id: workspace?.repository_id || form.value.repository_id,
    device_id: workspace?.device_id || form.value.device_id,
    parameters,
    expected_state: expected || { head: workspace?.snapshot?.head ?? null },
  };
  const fingerprint = JSON.stringify(request);
  const key = pendingRequests.get(fingerprint) || window.crypto.randomUUID();
  pendingRequests.set(fingerprint, key);
  const job = await api("jobs", "POST", { ...request, idempotency_key: key });
  pendingRequests.delete(fingerprint);
  return job;
}
async function quick(operation: string, workspace: Row) {
  await action(async () => {
    focused.value = await submitJob(operation, workspace, { remote: "origin" });
    tab.value = "jobs";
  });
}
async function previewCommit() {
  await action(async () => {
    const job = await submitJob("preview", operationWorkspace.value, {
      paths: files(),
    });
    pendingPreview.value = job.id;
  });
}
async function submit() {
  await action(async () => {
    const f = form.value;
    if (modal.value === "project") {
      const created = await api("projects", "POST", {
        name: f.name,
        description: f.description,
      });
      selected.value = created.id;
    } else if (modal.value === "editProject") {
      await api(`projects/${f.id}`, "PATCH", {
        name: f.name,
        description: f.description,
        archived: f.archived,
        revision: f.revision,
      });
    } else if (modal.value === "repository") {
      await api("repositories", "POST", {
        project_id: selected.value,
        name: f.name,
        create_hosted: f.create_hosted,
        remote_url: f.create_hosted ? undefined : f.remote_url,
      });
    } else if (modal.value === "register") {
      await api("workspaces", "POST", {
        repository_id: f.repository_id,
        device_id: f.device_id,
        path: f.path,
      });
    } else {
      const parameters: Row = {};
      if (["clone", "worktree"].includes(modal.value)) parameters.path = f.path;
      if (["branch", "worktree"].includes(modal.value)) {
        parameters.name = f.name;
        parameters.base = f.base;
      }
      if (modal.value === "commit") {
        parameters.paths = files();
        parameters.message = f.message;
      }
      if (modal.value === "push") {
        parameters.remote = f.remote;
        parameters.local_ref = f.local_ref;
        parameters.remote_ref = f.remote_ref;
      }
      focused.value = await submitJob(
        modal.value,
        operationWorkspace.value,
        parameters,
        preview.value?.expected_state,
      );
      tab.value = "jobs";
    }
    close();
  });
}
async function pair() {
  await action(async () => {
    pairing.value = await api("pairings", "POST", {});
  });
}
async function revoke(device: Row) {
  if (
    !window.confirm(
      `撤销“${device.name}”的设备访问权限？正在执行的操作需要核对结果。`,
    )
  )
    return;
  await action(async () => {
    await api(`devices/${device.id}`, "DELETE");
  });
}
async function cancel(job: Row) {
  await action(async () => {
    await api(`jobs/${job.id}/cancel`, "POST", {});
  });
}
async function reconcile(job: Row) {
  if (
    !window.confirm("已经确认设备上的原 Git 进程结束，并检查了实际仓库状态？")
  )
    return;
  const reason = window.prompt("填写实际核对依据");
  if (!reason) return;
  const status = window.confirm("操作已经成功完成？选择“取消”将记录为失败。")
    ? "succeeded"
    : "failed";
  await action(async () => {
    await api(`jobs/${job.id}/reconcile`, "POST", {
      status,
      note: reason,
      confirmed_stopped: true,
    });
  });
}
async function removeWorkspace(workspace: Row) {
  if (
    !window.confirm(`移除工作区登记 ${workspace.path}？设备目录由你自行管理。`)
  )
    return;
  await action(async () => {
    await api(`workspaces/${workspace.id}`, "DELETE");
  });
}
onMounted(async () => {
  try {
    const session = await api("gateway-session");
    authenticated.value = session.authenticated;
    await refresh();
  } catch (e) {
    error.value = (e as Error).message;
  }
  timer = setInterval(refresh, 3000);
});
onUnmounted(() => {
  disposed = true;
  if (timer) clearInterval(timer);
});
</script>

<template>
  <div class="projects-shell">
    <aside class="project-sidebar">
      <a class="brand" href="/"
        ><FolderGit2 :size="24" /><span
          >本地工作站<small>Git 项目</small></span
        ></a
      >
      <div class="sidebar-heading">
        <span>项目</span
        ><button
          v-if="authenticated"
          class="icon-button"
          title="新建项目"
          @click="open('project')"
        >
          <Plus :size="18" />
        </button>
      </div>
      <button
        v-for="item in state.projects"
        :key="item.id"
        :class="['project-link', { selected: selected === item.id }]"
        @click="
          selected = item.id;
          focused = null;
        "
      >
        <FolderGit2 :size="17" /><span>{{ item.name }}</span>
      </button>
      <p v-if="authenticated && !state.projects.length" class="sidebar-empty">
        创建项目，关联仓库和设备工作区。
      </p>
      <div class="sidebar-footer">
        <a href="/git-admin/"><Settings :size="16" /> 服务管理</a
        ><button v-if="authenticated" @click="logout">
          <LogOut :size="16" /> 退出登录
        </button>
      </div>
    </aside>
    <main>
      <header class="topbar">
        <span>项目工作台</span>
        <div>
          <span v-if="lastUpdated" class="muted">更新于 {{ lastUpdated }}</span
          ><button
            v-if="authenticated"
            class="icon-button"
            title="刷新"
            :disabled="loading"
            @click="refresh"
          >
            <RefreshCw :size="17" />
          </button>
        </div>
      </header>
      <p v-if="error" class="error-banner" role="alert">
        <AlertCircle :size="18" />{{ error
        }}<button class="icon-button" @click="error = ''">×</button>
      </p>
      <section v-if="!authenticated" class="login-panel">
        <GitBranch :size="36" />
        <h1>连接你的项目</h1>
        <p>登录后查看仓库、设备工作区和 Git 任务。</p>
        <form @submit.prevent="login">
          <label
            >管理员密钥<input
              v-model="password"
              type="password"
              required
              autocomplete="off"
              placeholder="输入网关管理员密钥" /></label
          ><button class="primary" :disabled="busy">
            {{ busy ? "连接中…" : "登录项目工作台" }}
          </button>
        </form>
      </section>
      <div v-else class="workspace-content">
        <section class="page-heading">
          <div>
            <p class="eyebrow">{{ project ? "PROJECT" : "WORKSPACE" }}</p>
            <h1>{{ project?.name || "你的 Git 项目" }}</h1>
            <p class="muted">
              {{
                project?.description ||
                "在一个入口查看仓库和各设备上的工作进展。"
              }}
            </p>
          </div>
          <div class="heading-actions">
            <button class="primary" @click="open('project')">
              <Plus :size="16" />新建项目
            </button>
            <button v-if="project" @click="open('editProject')">
              编辑项目{{ project.archived ? " · 已归档" : "" }}
            </button>
          </div>
        </section>
        <div class="summary-grid">
          <div>
            <span>关联仓库</span><strong>{{ repositories.length }}</strong>
          </div>
          <div>
            <span>工作区</span><strong>{{ workspaces.length }}</strong>
          </div>
          <div>
            <span>已登记设备</span
            ><strong>{{
              state.devices.filter((d) => !d.revoked_at).length
            }}</strong>
          </div>
          <div>
            <span>待处理任务</span><strong>{{ activeJobs }}</strong>
          </div>
        </div>
        <nav class="tabs">
          <button
            :class="{ active: tab === 'workspaces' }"
            @click="tab = 'workspaces'"
          >
            工作区</button
          ><button
            :class="{ active: tab === 'repositories' }"
            @click="tab = 'repositories'"
          >
            仓库</button
          ><button
            :class="{ active: tab === 'devices' }"
            @click="tab = 'devices'"
          >
            设备</button
          ><button :class="{ active: tab === 'jobs' }" @click="tab = 'jobs'">
            任务记录
          </button>
        </nav>
        <section v-if="tab === 'workspaces'">
          <div class="section-toolbar">
            <h2>设备工作区</h2>
            <div>
              <button
                :disabled="!repositories.length"
                @click="open('register')"
              >
                登记已有目录</button
              ><button :disabled="!repositories.length" @click="open('clone')">
                <Plus :size="15" />克隆仓库
              </button>
            </div>
          </div>
          <div v-if="!workspaces.length" class="empty">
            <FolderGit2 :size="32" />
            <h3>还没有工作区</h3>
            <p>关联仓库并配对设备后，可以登记已有目录或创建 clone。</p>
          </div>
          <article v-for="w in workspaces" :key="w.id" class="workspace-card">
            <div class="card-title">
              <div>
                <h3>{{ repoName(w.repository_id) }}</h3>
                <p class="path">{{ w.path || "等待设备确认目录" }}</p>
              </div>
              <span class="device-tag"
                ><Monitor :size="14" />{{ deviceName(w.device_id) }}</span
              >
            </div>
            <div class="workspace-state">
              <span
                ><GitBranch :size="16" />{{
                  w.snapshot?.branch ||
                  (w.snapshot?.head ? "Detached HEAD" : "尚无提交")
                }}</span
              ><code>{{ w.snapshot?.head?.slice(0, 10) || "—" }}</code
              ><span :class="w.snapshot?.dirty ? 'modified' : 'muted'">{{
                w.snapshot
                  ? w.snapshot.dirty
                    ? "有未提交修改"
                    : "工作区干净"
                  : "等待状态上报"
              }}</span
              ><span class="muted"
                >↑ {{ w.snapshot?.ahead ?? "—" }} ↓
                {{ w.snapshot?.behind ?? "—" }}</span
              >
            </div>
            <p class="observed">
              观测 {{ date(w.snapshot?.observed_at) }} · 最近 fetch
              {{ date(w.snapshot?.last_fetch_at) }}
            </p>
            <div class="card-actions">
              <button :disabled="busy" @click="quick('status', w)">
                刷新状态</button
              ><button :disabled="busy" @click="quick('diff', w)">差异</button
              ><button :disabled="busy" @click="quick('fetch', w)">Fetch</button
              ><button @click="open('branch', w)">新分支</button
              ><button @click="open('worktree', w)">Worktree</button
              ><button @click="open('commit', w)">提交</button
              ><button @click="open('push', w)">推送</button
              ><button :disabled="busy" @click="quick('ff_update', w)">
                快进更新</button
              ><button class="subtle" @click="removeWorkspace(w)">
                移除登记
              </button>
            </div>
          </article>
        </section>
        <section v-if="tab === 'repositories'">
          <div class="section-toolbar">
            <h2>项目仓库</h2>
            <button :disabled="!selected" @click="open('repository')">
              <Plus :size="15" />关联仓库
            </button>
          </div>
          <div v-if="!repositories.length" class="empty">
            <GitBranch :size="32" />
            <h3>为项目关联 Git 仓库</h3>
            <p>创建私有 Gitea 仓库，或登记已有远端地址。</p>
          </div>
          <article v-for="r in repositories" :key="r.id" class="workspace-card">
            <div class="card-title">
              <h3>{{ r.name }}</h3>
              <a
                v-if="r.html_url"
                :href="r.html_url"
                target="_blank"
                rel="noopener noreferrer"
                >打开仓库 <ArrowUpRight :size="15"
              /></a>
            </div>
            <p class="path">{{ r.remote_url || r.clone_url }}</p>
            <p class="muted">
              {{ r.provider_id ? "Gitea 私有托管" : "已关联远端" }}
            </p>
            <template v-if="state.hosting?.[r.id]">
              <p v-if="state.hosting[r.id]?.error" class="muted">
                {{ state.hosting[r.id]?.error }}
              </p>
              <template v-else>
                <p class="muted">
                  默认分支 {{ state.hosting[r.id]?.default_branch || "—" }} ·
                  最近采集 {{ date(state.hosting[r.id]?.observed_at) }}
                </p>
                <p
                  v-for="pr in state.hosting[r.id]?.pull_requests || []"
                  :key="pr.number"
                >
                  <a
                    :href="pr.html_url"
                    target="_blank"
                    rel="noopener noreferrer"
                    >#{{ pr.number }} {{ pr.title }}</a
                  >
                </p>
              </template>
            </template>
          </article>
        </section>
        <section v-if="tab === 'devices'">
          <div class="section-toolbar">
            <h2>执行设备</h2>
            <button :disabled="busy" @click="pair">
              <Plus :size="15" />配对设备
            </button>
          </div>
          <div v-if="pairing" class="pairing-box">
            <h3>在设备上运行 Agent 配对</h3>
            <p>
              配对码 <code>{{ pairing.code }}</code> · 有效期至
              {{ date(pairing.expires_at) }}
            </p>
            <p>
              Agent 中心地址 <code>{{ gatewayOrigin }}/git-agent-api/v1</code>
            </p>
            <button @click="pairing = null">关闭配对信息</button>
          </div>
          <div v-if="!state.devices.length" class="empty">
            <Monitor :size="32" />
            <h3>连接第一台设备</h3>
            <p>Agent 在设备上执行 Git 操作，并上报工作区状态。</p>
          </div>
          <article
            v-for="d in state.devices"
            :key="d.id"
            class="workspace-card"
          >
            <div class="card-title">
              <h3>{{ d.name }}</h3>
              <span
                :class="[
                  'status',
                  d.revoked_at ? 'failed' : d.online ? 'succeeded' : 'queued',
                ]"
                >{{
                  d.revoked_at ? "已撤销" : d.online ? "在线" : "离线"
                }}</span
              >
            </div>
            <p class="muted">
              最近心跳 {{ date(d.last_seen || d.last_seen_at) }}
            </p>
            <button
              v-if="!d.revoked_at"
              class="subtle"
              :disabled="busy"
              @click="revoke(d)"
            >
              撤销设备
            </button>
          </article>
        </section>
        <section v-if="tab === 'jobs'">
          <div class="section-toolbar">
            <h2>任务记录</h2>
            <span class="muted"
              >{{ jobs.length }} 条{{
                state.truncated?.jobs ? "（展示最近任务）" : ""
              }}</span
            >
          </div>
          <div v-if="!jobs.length" class="empty">
            <Clock :size="32" />
            <h3>尚无 Git 任务</h3>
            <p>工作区操作会在这里记录执行状态与结果。</p>
          </div>
          <button
            v-for="job in jobs"
            :key="job.id"
            class="job-row"
            @click="focused = job"
          >
            <CheckCircle2
              v-if="job.status === 'succeeded'"
              :size="19"
            /><AlertCircle
              v-else-if="['failed', 'uncertain'].includes(job.status)"
              :size="19"
            /><Clock v-else :size="19" /><span
              ><strong>{{ operationLabel(job.operation) }}</strong
              ><small>{{ date(job.created_at) }}</small></span
            ><span class="job-device">{{ deviceName(job.device_id) }}</span
            ><span :class="['status', job.status]">{{
              statusLabel(job.status)
            }}</span>
          </button>
          <article v-if="focused" class="job-detail">
            <div class="card-title">
              <h3>
                {{ operationLabel(focused.operation) }} ·
                {{ statusLabel(focused.status) }}
              </h3>
              <button class="icon-button" @click="focused = null">×</button>
            </div>
            <p class="path">{{ focused.id }}</p>
            <pre>{{
              typeof focused.result?.diff === "string"
                ? focused.result.diff
                : focused.error ||
                  JSON.stringify(focused.result || focused.parameters, null, 2)
            }}</pre>
            <button
              v-if="['queued', 'leased', 'running'].includes(focused.status)"
              :disabled="busy"
              @click="cancel(focused)"
            >
              请求取消</button
            ><button
              v-if="focused.status === 'uncertain'"
              :disabled="busy"
              @click="reconcile(focused)"
            >
              记录人工核对结果
            </button>
          </article>
        </section>
      </div>
    </main>
    <div v-if="modal" class="modal-backdrop" @click.self="close">
      <section
        class="modal"
        role="dialog"
        aria-modal="true"
        :aria-label="modal === 'project' ? '新建项目' : operationLabel(modal)"
      >
        <div class="card-title">
          <h2>{{ modalNames[modal] || operationLabel(modal) }}</h2>
          <button class="icon-button" @click="close">×</button>
        </div>
        <form @submit.prevent="submit">
          <label
            v-if="
              [
                'project',
                'editProject',
                'repository',
                'branch',
                'worktree',
              ].includes(modal)
            "
            >名称<input v-model="form.name" required autocomplete="off"
          /></label>
          <label v-if="['project', 'editProject'].includes(modal)"
            >项目描述<textarea v-model="form.description" rows="3" />
          </label>
          <label v-if="modal === 'editProject'" class="checkbox"
            ><input v-model="form.archived" type="checkbox" />归档项目</label
          >
          <template v-if="modal === 'repository'"
            ><label class="checkbox"
              ><input v-model="form.create_hosted" type="checkbox" />创建 Gitea
              私有仓库</label
            ><label v-if="!form.create_hosted"
              >远端地址<input
                v-model="form.remote_url"
                required
                placeholder="ssh://git@host/owner/repository.git" /></label
          ></template>
          <template v-if="['register', 'clone'].includes(modal)"
            ><label
              >仓库<select v-model="form.repository_id" required>
                <option v-for="r in repositories" :key="r.id" :value="r.id">
                  {{ r.name }}
                </option>
              </select></label
            ><label
              >执行设备<select v-model="form.device_id" required>
                <option
                  v-for="d in state.devices.filter((d) => !d.revoked_at)"
                  :key="d.id"
                  :value="d.id"
                >
                  {{ d.name }}
                </option>
              </select></label
            ></template
          >
          <label v-if="['register', 'clone', 'worktree'].includes(modal)"
            >设备上的绝对路径<input
              v-model="form.path"
              required
              placeholder="/path/to/project"
          /></label>
          <label v-if="['branch', 'worktree'].includes(modal)"
            >基准 commit<input v-model="form.base" required
          /></label>
          <template v-if="modal === 'commit'"
            ><label
              >提交文件，每行一个相对路径<textarea
                v-model="form.paths"
                rows="4"
                required
                @input="
                  preview = null;
                  pendingPreview = '';
                "
              /></label
            ><label
              >提交说明<textarea
                v-model="form.message"
                rows="3"
                required
              /></label
            ><button
              type="button"
              :disabled="busy || !!pendingPreview || !files().length"
              @click="previewCommit"
            >
              {{ pendingPreview ? "等待设备生成预览…" : "预览本次提交" }}
            </button>
            <pre v-if="preview" class="diff-preview">{{
              preview.diff || "没有可显示的文本差异，请核对文件列表。"
            }}</pre>
            <p v-if="preview" class="muted">
              提交前会再次验证 HEAD、暂存区和选定文件。
            </p></template
          >
          <template v-if="modal === 'push'"
            ><label>Remote<input v-model="form.remote" required /></label
            ><label>本地 ref<input v-model="form.local_ref" required /></label
            ><label
              >远端分支（完整 ref）<input
                v-model="form.remote_ref"
                required
                placeholder="refs/heads/main"
            /></label>
            <p class="muted">
              推送将更新所选远端分支，执行结果会记录在任务中。
            </p></template
          >
          <div class="modal-actions">
            <button type="button" @click="close">取消</button
            ><button
              class="primary"
              :disabled="busy || (modal === 'commit' && !preview)"
            >
              {{
                busy
                  ? "提交中…"
                  : modal === "commit"
                    ? "确认提交"
                    : modal === "push"
                      ? "确认推送"
                      : "确认"
              }}
            </button>
          </div>
        </form>
      </section>
    </div>
  </div>
</template>
