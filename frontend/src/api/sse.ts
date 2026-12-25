export interface ServerEvent {
  id: string | null;
  event: string;
  data: string;
}

/** Incremental parser for the event stream format. Chunks may end anywhere, even inside a line. */
export function createEventParser(onEvent: (event: ServerEvent) => void) {
  let buffer = '';
  let id: string | null = null;
  let event = '';
  let data: string[] = [];

  function line(text: string) {
    if (text === '') {
      if (data.length > 0) onEvent({ id, event: event || 'message', data: data.join('\n') });
      id = null;
      event = '';
      data = [];
      return;
    }
    const colon = text.indexOf(':');
    if (colon === 0) return;
    const field = colon < 0 ? text : text.slice(0, colon);
    const value = colon < 0 ? '' : text.slice(colon + 1).replace(/^ /, '');
    if (field === 'data') data.push(value);
    else if (field === 'event') event = value;
    else if (field === 'id') id = value;
  }

  return (chunk: string) => {
    buffer += chunk;
    // A lone \r at the end may be the first half of \r\n, so it waits for the next chunk.
    const lines = buffer.split(/\r\n|\n|\r(?!$)/);
    buffer = lines.pop() ?? '';
    for (const text of lines) line(text);
  };
}
