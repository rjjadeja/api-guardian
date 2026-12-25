'use strict';

/* Finds the route template of a request. The raw path never leaves this module. */

const UNMATCHED = '__unmatched__';
const VALID = /^\/[^?#\s]{0,199}$/;
/** Values that stand in for a path segment to find out whether it is a parameter. */
const PROBES = ['agprobe', '7391846205', '3f2b8c1e-5d4a-4b6f-9e7d-2a1c0b9d8e7f'];

/**
 * The parts of Express that are read here, in versions 4 and 5.
 * @typedef {{ path?: string, params?: Record<string, unknown> }} Match
 * @typedef {{ path: unknown }} Route
 * @typedef {{
 *   name: string,
 *   route?: Route,
 *   handle: { stack?: Layer[] },
 *   path?: string,
 *   params?: Record<string, unknown>,
 *   match(path: string): boolean | Match,
 * }} Layer
 * @typedef {{ parent?: App, _router?: { stack: Layer[] }, router?: { stack: Layer[] } }} App
 * @typedef {{
 *   app?: App,
 *   route?: Route,
 *   baseUrl?: string,
 *   originalUrl?: string,
 *   params?: Record<string, unknown>,
 * }} RoutedRequest
 * @typedef {{ prefix: string, params: Record<string, unknown> }} Mount
 */

/**
 * @param {RoutedRequest} req request after the application has handled it
 * @returns {{ route: string, resource: string | null }}
 */
function describeRoute(req) {
  const unmatched = { route: UNMATCHED, resource: null };
  if (!req.route) return unmatched;
  const path = (req.originalUrl ?? '').split('?')[0];
  // `baseUrl` holds the real values of parameters in a mount path, so it is never used itself.
  const mount = req.baseUrl ? findMount(req, path) : { prefix: '', params: {} };
  if (!mount) return unmatched;
  const own = templateOf(req.route.path, path.slice(req.baseUrl?.length ?? 0) || '/');
  if (own === null) return unmatched;
  const route = own === '/' && mount.prefix ? mount.prefix : mount.prefix + own;
  if (!VALID.test(route)) return unmatched;

  const names = [...route.matchAll(/\{([^{}]+)\}/g)].map((match) => match[1]);
  const last = names.at(-1);
  const value = last === undefined ? undefined : (req.params?.[last] ?? mount.params[last]);
  const text = Array.isArray(value) ? value.join('/') : String(value ?? '');
  return { route, resource: text || null };
}

/**
 * Rewrite an Express path to `{name}` form. Regular expressions give null.
 * @param {unknown} path
 * @param {string} actual path of the request below the mount, used to pick from a list
 * @returns {string | null}
 */
function templateOf(path, actual) {
  if (Array.isArray(path)) {
    const templates = path.map((item) => templateOf(item, actual));
    return templates.find((template) => template !== null && fits(template, actual)) ?? null;
  }
  if (typeof path !== 'string') return null;
  const template = path
    .replace(/[{}]/g, '')
    .replace(/:"([^"]+)"/g, '{$1}')
    .replace(/:(\w+)(\((?:\\.|[^()\\])*\))?[?+*]?/g, '{$1}')
    .replace(/\*([A-Za-z_]\w*)/g, '{$1}');
  return template.startsWith('/') ? template : `/${template}`;
}

/**
 * @param {string} template
 * @param {string} actual
 */
function fits(template, actual) {
  const expected = template.split('/');
  const segments = actual.split('/');
  return (
    expected.length === segments.length &&
    expected.every((part, index) => part.includes('{') || part === segments[index])
  );
}

/**
 * Follow the router tree from the outermost application to the route that handled the request.
 * @param {RoutedRequest} req
 * @param {string} path
 */
function findMount(req, path) {
  /** @type {App[]} */
  const apps = [];
  for (let app = req.app; app; app = app.parent) apps.unshift(app);
  if (apps.length === 0) return null;
  return search(stackOf(apps[0]), path, /** @type {Route} */ (req.route), apps.slice(1));
}

/**
 * Express 4 keeps the result of a match on the layer, newer versions return it.
 * @param {Layer} layer
 * @param {string} path
 * @returns {{ path: string, params: Record<string, unknown> } | null}
 */
function matchLayer(layer, path) {
  const result = layer.match(path);
  if (!result) return null;
  const match = result === true ? layer : result;
  if (typeof match.path !== 'string') return null;
  return { path: match.path, params: { ...match.params } };
}

/** @param {App} app */
function stackOf(app) {
  // Express 4 throws when `router` is read, so `_router` has to be tried first.
  return (app._router ?? app.router)?.stack ?? [];
}

/**
 * @param {Layer[]} stack
 * @param {string} path
 * @param {Route} route
 * @param {App[]} apps mounted applications that are still to be entered
 * @returns {Mount | null}
 */
function search(stack, path, route, apps) {
  for (const layer of stack) {
    if (layer.route === route) return { prefix: '', params: {} };
    const mounted = layer.name === 'mounted_app' && apps.length > 0;
    const inner = mounted ? stackOf(apps[0]) : layer.handle.stack;
    const match = layer.route || !inner ? null : matchLayer(layer, path);
    if (!match || !inner) continue;

    const matched = match.path.replace(/\/$/, '');
    const rest = path.slice(matched.length) || '/';
    if (!rest.startsWith('/')) continue;
    const found = search(inner, rest, route, mounted ? apps.slice(1) : apps);
    if (!found) continue;
    const own = describeMount(layer, matched, match.params);
    return own && { prefix: own.prefix + found.prefix, params: { ...own.params, ...found.params } };
  }
  return null;
}

/**
 * Express does not keep the template of a mount path. A segment is a parameter when the layer
 * also matches with another value in its place. Gives null unless every parameter was located.
 * @param {Layer} layer
 * @param {string} matched
 * @param {Record<string, unknown>} params
 * @returns {Mount | null}
 */
function describeMount(layer, matched, params) {
  const segments = matched.split('/');
  const template = [...segments];
  let located = 0;
  for (let index = 1; index < segments.length; index += 1) {
    for (const probe of PROBES) {
      const candidate = segments.map((part, at) => (at === index ? probe : part)).join('/');
      const match = matchLayer(layer, candidate);
      if (match?.path !== candidate) continue;
      const name = Object.entries(match.params).find(([, value]) => value === probe)?.[0];
      if (name === undefined) return null;
      template[index] = `{${name}}`;
      located += 1;
      break;
    }
  }
  const present = Object.values(params).filter((value) => value !== undefined).length;
  return present === located ? { prefix: template.join('/'), params } : null;
}

module.exports = { UNMATCHED, describeRoute, templateOf };
