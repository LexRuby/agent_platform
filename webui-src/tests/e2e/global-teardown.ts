import { execFileSync } from 'node:child_process';

const PYTHON = '/root/miniconda3/envs/agentforge/bin/python';

export default async function globalTeardown() {
	const token = process.env.E2E_SESSION_TOKEN;
	if (!token) return;
	execFileSync(PYTHON, ['-c', `
import redis
redis.Redis(host='localhost', port=6379, decode_responses=True).delete(
    'agentforge:sess:' + ${JSON.stringify(token)},
)
`], { encoding: 'utf-8' });
}
