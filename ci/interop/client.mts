import assert from 'node:assert/strict';
import OpenAI from 'openai';

const port = Number(process.argv[2]);
assert(Number.isInteger(port) && port > 0 && port <= 65535);
const client = new OpenAI({baseURL: `http://127.0.0.1:${port}/v1`,
  apiKey: 'synthetic-gateway', maxRetries: 0, timeout: 5000});
const body = (model: string) => ({
  model, provider: 'openai', max_tokens: 8, temperature: 0, top_p: 0.5,
  messages: [{role: 'user' as const, content: 'fixture'}],
});
const chat = client.chat.completions;
const plain = await chat.create(body('plain'));
assert.equal(plain.choices[0].message.content, 'ready');
assert.equal(plain.usage?.prompt_tokens, null);
assert.equal(plain.usage?.completion_tokens, null);

const fragments: string[] = [];
let output: number | undefined;
for await (const chunk of await chat.create({...body('tools'), stream: true})) {
  const arg = chunk.choices[0]?.delta.tool_calls?.[0]?.function?.arguments;
  if (arg !== undefined) fragments.push(arg);
  if (chunk.usage) output = chunk.usage.completion_tokens;
}
assert.deepEqual(fragments, ['', '{}']);
assert.equal(output, 1);
await assert.rejects(chat.create(body('plain'), {headers: {Authorization: 'Bearer wrong'}}), {status: 401});
await assert.rejects(chat.create(body('bad model')), {status: 422});
await assert.rejects(client.responses.create({model: 'fixture', input: 'fixture'}), {status: 404});
await assert.rejects(chat.create(body('lost')), {status: 503});
const seen: string[] = [];
await assert.rejects(async () => {
  for await (const chunk of await chat.create({...body('partial'), stream: true})) {
    const text = chunk.choices[0]?.delta.content;
    if (text) seen.push(text);
  }
}, OpenAI.APIError);
assert.deepEqual(seen, ['first']);
