const SENT = [
  ['method', '"DELETE"'],
  ['route', '"/invoices/{id}"'],
  ['status', '204'],
  ['latency_ms', '38.2'],
  ['client_id', '"9f2c4b7a1d3e5f60"'],
  ['authenticated', 'true'],
];
const NEVER = [
  'Request and response bodies',
  'Header values and tokens',
  'Query strings',
  'Real identifiers in paths',
];

/** Shows what the product works with. The event is an example of the documented format. */
export function AuthPreview() {
  return (
    <aside className="auth__side">
      <h2>Knows that something is wrong, without reading your data</h2>
      <p>
        API Guardian learns how your API usually behaves from request metadata, flags what is
        unusual for review, and puts related signals on one timeline.
      </p>
      <div className="auth__event">
        <div>
          <h3>What a request looks like to us</h3>
          <pre>
            {SENT.map(([name, value]) => (
              <span key={name}>
                <span>{name}</span> {value}
                {'\n'}
              </span>
            ))}
          </pre>
        </div>
        <div>
          <h3>What never leaves your application</h3>
          <ul>
            {NEVER.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      </div>
    </aside>
  );
}
