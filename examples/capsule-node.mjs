// Trusted host controls executable, recipe, project, state directory and job ID.
import {execFile} from 'node:child_process';
import {isAbsolute, join} from 'node:path';

export function invoke(cli, recipe, project, requestId, prompt, privateDir) {
  return run(cli, recipe, project, requestId, prompt, privateDir, 'chat.private');
}

// Only call with an explicitly public query and an operator-owned limit.
export function searchWikipedia(cli, recipe, project, requestId, query, dailyLimit, privateDir) {
  if (!Number.isInteger(dailyLimit) || dailyLimit < 1 || dailyLimit > 60)
    throw new RangeError('Expected a Wikipedia request limit of 1..60');
  return run(cli, recipe, project, requestId, query, privateDir, 'search.wikipedia', dailyLimit);
}

function run(cli, recipe, project, requestId, prompt, privateDir, capability, limit) {
  if (!isAbsolute(cli) || !isAbsolute(recipe) || typeof prompt !== 'string')
    throw new TypeError('Expected absolute paths and a text prompt');
  // Optional Linux desktop binding. The trusted host creates a private directory first.
  if (privateDir !== undefined && (process.platform !== 'linux' || !isAbsolute(privateDir)))
    throw new TypeError('Expected an absolute private Linux directory');
  const env = privateDir ? {
    PATH: '', HOME: privateDir, TMPDIR: privateDir, LANG: 'C.UTF-8',
    AI_CORE_STATE_DB: join(privateDir, 'state.db'),
  } : process.env;
  if (privateDir && capability === 'search.wikipedia') {
    for (const key of ['AI_CORE_SEARCH_ENABLED', 'AI_CORE_SEARCH_DAILY_LIMITS',
                       'AI_CORE_SEARCH_MONTHLY_LIMITS', 'AI_CORE_TIMEOUT_SECONDS']) {
      if (process.env[key] !== undefined) env[key] = process.env[key];
    }
  }
  return new Promise((resolve, reject) => {
    const uncertain = () => reject(new Error('No verified receipt. Inspect the job before retrying.'));
    const common = [recipe, '--project', project, '--request-id', requestId];
    const args = capability === 'chat.private'
      ? ['capsule', 'invoke', ...common, '--prompt-stdin']
      : ['capsule', 'search', ...common, '--query-stdin', '--allow-wikipedia', '--daily-limit', String(limit)];
    const child = execFile(cli, args, {
      shell: false, timeout: 70000, maxBuffer: 2 ** 20, encoding: 'utf8',
      cwd: privateDir, env: {...env, PYTHONUTF8: '1'},
    }, (err, stdout) => {
      if (err && (err.code !== 2 || err.killed)) return uncertain();
      try {
        const result = JSON.parse(stdout);
        const r = result.receipt;
        if (r.capability !== capability || r.project !== project || r.request_id !== requestId ||
            typeof r.status !== 'string' || (r.status === 'completed') !== !err) return uncertain();
        resolve(result); // Non-completion receipts require host review.
      } catch {
        uncertain();
      }
    });
    child.stdin?.on('error', uncertain);
    child.stdin?.end(prompt);
  });
}
