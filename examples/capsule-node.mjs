// Trusted host controls executable, recipe, project, state directory and job ID.
import {execFile} from 'node:child_process';
import {isAbsolute, join} from 'node:path';

export function invoke(cli, recipe, project, requestId, prompt, privateDir) {
  if (!isAbsolute(cli) || !isAbsolute(recipe) || typeof prompt !== 'string')
    throw new TypeError('Expected absolute paths and a text prompt');
  // Optional Linux desktop binding. The trusted host creates a private directory first.
  if (privateDir !== undefined && (process.platform !== 'linux' || !isAbsolute(privateDir)))
    throw new TypeError('Expected an absolute private Linux directory');
  const env = privateDir ? {
    PATH: '', HOME: privateDir, TMPDIR: privateDir, LANG: 'C.UTF-8',
    AI_CORE_STATE_DB: join(privateDir, 'state.db'),
  } : process.env;
  return new Promise((resolve, reject) => {
    const uncertain = () => reject(new Error('No verified receipt. Inspect the job before retrying.'));
    const args = ['capsule', 'invoke', recipe, '--project', project,
                  '--request-id', requestId, '--prompt-stdin'];
    const child = execFile(cli, args, {
      shell: false, timeout: 70000, maxBuffer: 2 ** 20, encoding: 'utf8',
      cwd: privateDir, env: {...env, PYTHONUTF8: '1'},
    }, (err, stdout) => {
      if (err && (err.code !== 2 || err.killed)) return uncertain();
      try {
        const result = JSON.parse(stdout);
        const r = result.receipt;
        if (r.project !== project || r.request_id !== requestId ||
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
