import { expect, it } from 'vitest';
import { createEventParser, type ServerEvent } from './sse';

function parse(...chunks: string[]) {
  const events: ServerEvent[] = [];
  const feed = createEventParser((event) => events.push(event));
  chunks.forEach(feed);
  return events;
}

it('reads the id, the name and the data of an event', () => {
  expect(parse('id: 7-0\nevent: metrics\ndata: {"a":1}\n\n')).toEqual([
    { id: '7-0', event: 'metrics', data: '{"a":1}' },
  ]);
});

it('gives the same result wherever the chunks are cut', () => {
  const text =
    'id: 1\r\nevent: a\r\ndata: one\r\ndata: two\r\n\r\n: ping\r\n\r\ndata: three\r\n\r\n';
  const whole = parse(text);
  expect(whole).toEqual([
    { id: '1', event: 'a', data: 'one\ntwo' },
    { id: null, event: 'message', data: 'three' },
  ]);
  for (let cut = 1; cut < text.length; cut += 1) {
    expect(parse(text.slice(0, cut), text.slice(cut))).toEqual(whole);
  }
});

it('ignores comments and an event that is not complete', () => {
  expect(parse(': ping\n\n', 'retry: 3000\n\n', 'data: half')).toEqual([]);
});
