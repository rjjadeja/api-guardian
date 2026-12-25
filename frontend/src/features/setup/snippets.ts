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

export const snippets: Record<Framework, Snippet> = {
  fastapi: {
    install: 'pip install ./sdk/python',
    file: 'main.py',
    code: `from apiguardian import GuardianMiddleware

app.add_middleware(
    GuardianMiddleware,
    client_id=lambda request: getattr(request.state, "user_id", None),
)`,
    hook: 'client_id',
  },
  express: {
    install: 'npm install ./sdk/node',
    file: 'server.js',
    code: `const { guardian } = require('@api-guardian/node');

app.use(guardian({ clientId: (req) => req.user?.id }));`,
    hook: 'clientId',
  },
  nestjs: {
    install: 'npm install ./sdk/node',
    file: 'main.ts',
    code: `import { guardian } from '@api-guardian/node';

app.use(guardian({ clientId: (req) => req.user?.id }));`,
    hook: 'clientId',
  },
};

export function environment(apiUrl: string, key: string): string {
  return `API_GUARDIAN_URL=${apiUrl}\nAPI_GUARDIAN_KEY=${key}`;
}
