const assert = require("node:assert/strict");
const { AICoreClient } = require("../../build/client.js");
const { request, events } = require("../../contracts/retrieval/v1/example.json");

async function replay() {
  const client = new AICoreClient({
    fetchImpl: async (url, init) => {
      const search = url.endsWith("/v1/tools/web_search/events");
      if (search) assert.deepEqual(JSON.parse(init.body), request);
      else {
        assert.ok(url.endsWith("/v1/chat/completions"));
        assert.equal(JSON.parse(init.body).stream, true);
      }
      const messages = search ? events : [{ text: "测试" }];
      const frames = messages.map(item => JSON.stringify(item)).concat("[DONE]")
        .map(data => "data: " + data + "\r\n\r\n").join("");
      return new Response(new ReadableStream({
        start(controller) {
          for (const byte of new TextEncoder().encode(frames)) {
            controller.enqueue(Uint8Array.of(byte));
          }
          controller.close();
        }
      }));
    }
  });
  const actual = [];
  for await (const event of client.streamSearch(request.query, {provider: request.provider})) {
    actual.push(event);
  }
  assert.deepEqual(actual, events);
  const chat = [];
  for await (const chunk of client.streamChat({messages: []})) chat.push(chunk);
  assert.deepEqual(chat, [{text: "测试"}]);
}

replay().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
