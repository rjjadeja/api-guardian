export const FRAMEWORKS = [
  { value: 'fastapi', label: 'FastAPI' },
  { value: 'express', label: 'Express' },
  { value: 'nestjs', label: 'NestJS' },
] as const;
export type Framework = (typeof FRAMEWORKS)[number]['value'];

interface Snippet {
  install: string;
  file: string;
  code: string;
  hook: string;
}

const NODE_SDK =
  'npm install https://github.com/rjjadeja/api-guardian/releases/download/node-v1.0.0/api-guardian-node-1.0.0.tgz';

export const snippets: Record<Framework, Snippet> = {
  fastapi: {
    install:
      'pip install "git+https://github.com/rjjadeja/api-guardian.git#subdirectory=sdk/python"',
    file: 'main.py',
    code: `from apiguardian import GuardianMiddleware

app.add_middleware(
    GuardianMiddleware,
    client_id=lambda request: getattr(request.state, "user_id", None),
)`,
    hook: 'client_id',
  },
  express: {
    install: NODE_SDK,
    file: 'server.js',
    code: `const { guardian } = require('@api-guardian/node');

app.use(guardian({ clientId: (req) => req.user?.id }));`,
    hook: 'clientId',
  },
  nestjs: {
    install: NODE_SDK,
    file: 'main.ts',
    code: `import { guardian } from '@api-guardian/node';

app.use(guardian({ clientId: (req) => req.user?.id }));`,
    hook: 'clientId',
  },
};

export function environment(apiUrl: string, key: string): string {
  return `API_GUARDIAN_URL=${apiUrl}\nAPI_GUARDIAN_KEY=${key}`;
}
