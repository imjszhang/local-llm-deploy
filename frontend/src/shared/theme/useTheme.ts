import { onBeforeUnmount, onMounted, ref } from 'vue'

export type ThemeMode = 'dark' | 'light'
export type AccentPreset = 'gold' | 'vermilion' | 'chalk' | 'cobalt'

const THEME_KEY = 'local-llm-deploy.theme'
const ACCENT_KEY = 'local-llm-deploy.studio-accent'
const SIDEBAR_KEY = 'local-llm-deploy.sidebar'

const THEME_COLORS: Record<ThemeMode, string> = {
  dark: '#0b0b0c',
  light: '#ece8df',
}

const VALID_ACCENTS: AccentPreset[] = ['gold', 'vermilion', 'chalk', 'cobalt']

function readStoredTheme(): ThemeMode {
  try {
    const saved = localStorage.getItem(THEME_KEY)
    if (saved === 'light' || saved === 'dark') return saved
  } catch { /* ignore */ }
  return document.documentElement.dataset.theme === 'light' ? 'light' : 'dark'
}

function readStoredAccent(): AccentPreset {
  try {
    const saved = localStorage.getItem(ACCENT_KEY) as AccentPreset | null
    if (saved && VALID_ACCENTS.includes(saved)) return saved
  } catch { /* ignore */ }
  const attr = document.documentElement.dataset.accent as AccentPreset | undefined
  return attr && VALID_ACCENTS.includes(attr) ? attr : 'gold'
}

function readStoredSidebar(): boolean {
  try {
    return localStorage.getItem(SIDEBAR_KEY) === 'collapsed'
  } catch {
    return false
  }
}

export function applyTheme(mode: ThemeMode, accent?: AccentPreset) {
  const root = document.documentElement
  root.classList.add('theme-switching')
  root.dataset.theme = mode
  root.style.colorScheme = mode
  if (accent) root.dataset.accent = accent
  const meta = document.querySelector('meta[name="theme-color"]')
  if (meta) meta.setAttribute('content', THEME_COLORS[mode])
  void root.offsetWidth
  root.classList.remove('theme-switching')
}

export function useTheme() {
  const theme = ref<ThemeMode>(readStoredTheme())
  const accent = ref<AccentPreset>(readStoredAccent())
  const sidebarCollapsed = ref<boolean>(readStoredSidebar())

  function setTheme(mode: ThemeMode) {
    theme.value = mode
    applyTheme(mode, accent.value)
    try { localStorage.setItem(THEME_KEY, mode) } catch { /* ignore */ }
  }

  function toggleTheme() {
    setTheme(theme.value === 'dark' ? 'light' : 'dark')
  }

  function setAccent(preset: AccentPreset) {
    accent.value = preset
    applyTheme(theme.value, preset)
    try { localStorage.setItem(ACCENT_KEY, preset) } catch { /* ignore */ }
  }

  function toggleSidebar() {
    sidebarCollapsed.value = !sidebarCollapsed.value
    try { localStorage.setItem(SIDEBAR_KEY, sidebarCollapsed.value ? 'collapsed' : 'expanded') } catch { /* ignore */ }
  }

  function onStorage(event: StorageEvent) {
    if (event.key === THEME_KEY) {
      theme.value = event.newValue === 'light' ? 'light' : 'dark'
      applyTheme(theme.value, accent.value)
    } else if (event.key === ACCENT_KEY && event.newValue && VALID_ACCENTS.includes(event.newValue as AccentPreset)) {
      accent.value = event.newValue as AccentPreset
      applyTheme(theme.value, accent.value)
    }
  }

  onMounted(() => {
    applyTheme(theme.value, accent.value)
    window.addEventListener('storage', onStorage)
  })

  onBeforeUnmount(() => {
    window.removeEventListener('storage', onStorage)
  })

  return {
    theme,
    accent,
    sidebarCollapsed,
    setTheme,
    toggleTheme,
    setAccent,
    toggleSidebar,
  }
}
