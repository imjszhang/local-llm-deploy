"""Device-local Git execution and durable task delivery."""

PROTOCOL_VERSION = 1
OPERATIONS = ('register', 'status', 'diff', 'preview', 'clone', 'branch', 'worktree',
              'commit', 'fetch', 'push', 'ff_update')
