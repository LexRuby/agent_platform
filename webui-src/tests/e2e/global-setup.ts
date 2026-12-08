import { execFileSync } from 'node:child_process';

const PYTHON = '/root/miniconda3/envs/agentforge/bin/python';

export default async function globalSetup() {
	const baseURL = process.env.E2E_BASE_URL ?? 'http://127.0.0.1:30000';
	const health = await fetch(`${baseURL}/health`);
	if (!health.ok) throw new Error(`agentforge health check failed: ${health.status}`);
	const token = execFileSync(PYTHON, ['-c', `
import secrets
import redis
token = secrets.token_urlsafe(32)
redis.Redis(host='localhost', port=6379, decode_responses=True).set(
    'agentforge:sess:' + token, ${JSON.stringify(process.env.E2E_USER ?? 'wangnan')}, ex=900,
)
print(token)
`], { encoding: 'utf-8' }).trim();
	if (!token) throw new Error('failed to create temporary E2E session');
	process.env.E2E_SESSION_TOKEN = token;
}
