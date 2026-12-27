// Trusted host controls executable, recipe, project, state directory and job ID.
import {execFile} from 'node:child_process';
import {isAbsolute} from 'node:path';

export function invoke(cli, recipe, project, requestId, prompt) {
  if (!isAbsolute(cli) || !isAbsolute(recipe) || typeof prompt !== 'string')
    throw new TypeError('Expected absolute paths and a text prompt');
  return new Promise((resolve, reject) => {
    const uncertain = () => reject(new Error('No verified receipt. Inspect the job before retrying.'));
    const args = ['capsule', 'invoke', recipe, '--project', project,
                  '--request-id', requestId, '--prompt-stdin'];
    const child = execFile(cli, args, {
      shell: false, timeout: 70000, maxBuffer: 2 ** 20, encoding: 'utf8',
      env: {...process.env, PYTHONUTF8: '1'},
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
