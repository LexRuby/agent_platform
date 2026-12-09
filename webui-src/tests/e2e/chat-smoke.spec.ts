import { expect, test, type BrowserContext } from '@playwright/test';

const BASE_URL = process.env.E2E_BASE_URL ?? 'http://127.0.0.1:30000';
const CLAIMS_AGENT = process.env.E2E_CLAIMS_AGENT ?? '专利权利要求智能体';
const MODEL = process.env.E2E_MODEL ?? 'doubao-seed-2-1-turbo-260628';

type SessionFixture = { agentId: string; sessionId: string };

async function createClaimsSession(context: BrowserContext): Promise<SessionFixture> {
	const agentsResponse = await context.request.get('/agent/');
	expect(agentsResponse.ok()).toBeTruthy();
	const agentsPayload = await agentsResponse.json();
	const agents = Array.isArray(agentsPayload) ? agentsPayload : agentsPayload.agents;
	const agent = agents.find((item) => item.data.name === CLAIMS_AGENT);
	expect(agent, `missing ${CLAIMS_AGENT}`).toBeTruthy();

	const credentialsResponse = await context.request.get('/credential/');
	expect(credentialsResponse.ok()).toBeTruthy();
	const credentialsPayload = await credentialsResponse.json();
	const credentials = Array.isArray(credentialsPayload)
		? credentialsPayload
		: credentialsPayload.credentials;
	const credential = credentials.find((item) => item.data.type === 'ark_credential');
	expect(credential, 'missing ARK credential').toBeTruthy();

	const response = await context.request.post('/sessions/', {
		data: {
			agent_id: agent.id,
			name: 'playwright-chat-smoke',
			chat_model_config: {
				type: 'ark_credential',
				credential_id: credential.id,
				model: MODEL,
				parameters: { temperature: 0.2 },
			},
		},
	});
	expect(response.status()).toBe(201);
	return { agentId: agent.id, sessionId: (await response.json()).session_id };
}

async function deleteSession(context: BrowserContext, fixture: SessionFixture) {
	await context.request.delete(`/sessions/${fixture.sessionId}`, {
		params: { agent_id: fixture.agentId },
	});
}

test.beforeEach(async ({ context }) => {
	await context.addCookies([{
		name: 'agentforge_session',
		value: process.env.E2E_SESSION_TOKEN!,
		url: BASE_URL,
		httpOnly: true,
	}]);
});

test('claims quick action sends one bounded request on a double click', async ({ page, context }) => {
	const fixture = await createClaimsSession(context);
	const requests: string[] = [];
	const pageErrors: string[] = [];
	page.on('pageerror', (error) => pageErrors.push(error.message));
	try {
		await page.route('**/chat/', async (route) => {
			requests.push(JSON.stringify(route.request().postDataJSON()));
			await new Promise((resolve) => setTimeout(resolve, 150));
			await route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({ status: 'started', session_id: fixture.sessionId }),
			});
		});
		await page.goto(`/chat/${fixture.agentId}/${fixture.sessionId}`);
		const button = page.getByRole('button', { name: '生成权利要求书', exact: true });
		await expect(button).toBeVisible();
		await button.evaluate((element) => {
			element.dispatchEvent(new MouseEvent('click', { bubbles: true }));
			element.dispatchEvent(new MouseEvent('click', { bubbles: true }));
		});
		await expect.poll(() => requests.length).toBe(1);
		expect(requests[0]).toContain('Final_result 或 result');
		expect(requests[0]).toContain('不要编造');
		expect(pageErrors).toEqual([]);
	} finally {
		await deleteSession(context, fixture);
	}
});

test('Enter cannot submit a second message while the first is in flight', async ({ page, context }) => {
	const fixture = await createClaimsSession(context);
	const requests: string[] = [];
	try {
		await page.route('**/chat/', async (route) => {
			requests.push(JSON.stringify(route.request().postDataJSON()));
			await new Promise((resolve) => setTimeout(resolve, 250));
			await route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({ status: 'started', session_id: fixture.sessionId }),
			});
		});
		await page.goto(`/chat/${fixture.agentId}/${fixture.sessionId}`);
		const input = page.locator('textarea').first();
		await input.fill('第一条消息');
		await input.press('Enter');
		await input.fill('运行中不应再次发送');
		await input.press('Enter');
		await expect.poll(() => requests.length).toBe(1);
		expect(requests[0]).toContain('第一条消息');
		expect(requests[0]).not.toContain('运行中不应再次发送');
	} finally {
		await deleteSession(context, fixture);
	}
});

test('skill usage example is copied to the real browser clipboard', async ({ page, context }) => {
	const fixture = await createClaimsSession(context);
	try {
		await context.grantPermissions(['clipboard-read', 'clipboard-write']);
		await page.goto(`/chat/${fixture.agentId}/${fixture.sessionId}`);
		await page.getByRole('button', { name: /^技能 \d+$/ }).click();
		const copyButton = page.getByRole('button', { name: '复制使用示例' }).first();
		await expect(copyButton).toBeVisible();
		await copyButton.click();
		await expect(page.getByText('使用示例已复制，粘贴到对话框即可')).toBeVisible();
		const clipboard = await page.evaluate(() => navigator.clipboard.readText());
		expect(clipboard).toContain('请使用「');
		expect(clipboard).toContain('当前工作区');
	} finally {
		await deleteSession(context, fixture);
	}
});


test('long Chinese artifact names stay intact and all download entries use the workspace API', async ({ page, context }) => {
	const fixture = await createClaimsSession(context);
	const artifactPath = '一种科技文献增强检索方法、装置及计算机可读存储介质_权利要求书_精炼稿.md';
	const requestedPaths: string[] = [];
	const now = new Date().toISOString();
	try {
		await page.route(`**/sessions/${fixture.sessionId}/messages*`, async (route) => {
			await route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({
					is_running: false,
					messages: [{
						id: 'artifact-message',
						role: 'assistant',
						name: '专利权利要求智能体',
						content: [{
							id: 'artifact-text',
							type: 'text',
							text: `[下载精炼稿](${artifactPath})`,
							created_at: now,
							finished_at: now,
						}],
						created_at: now,
						finished_at: now,
						finished_reason: 'completed',
					}],
				}),
			});
		});
		await page.route('**/workspace/directories?*', async (route) => {
			await route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({
					path: '',
					entries: [{ name: artifactPath, is_dir: false, size_bytes: 100, updated_at: 0 }],
				}),
			});
		});
		await page.route('**/workspace/files/download-token?*', async (route) => {
			requestedPaths.push(new URL(route.request().url()).searchParams.get('path') ?? '');
			await route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({ token: 'e2e-artifact-token' }),
			});
		});
		await page.route('**/workspace/files?*', async (route) => {
			await route.fulfill({
				status: 200,
				contentType: 'text/markdown; charset=utf-8',
				headers: { 'Content-Disposition': `attachment; filename*=UTF-8''${encodeURIComponent(artifactPath)}` },
				body: '# 权利要求书',
			});
		});

		await page.goto(`/chat/${fixture.agentId}/${fixture.sessionId}`);
		const markdownLink = page.getByRole('link', { name: '下载精炼稿', exact: true });
		await expect(markdownLink).toBeVisible();
		await expect(page.getByText('[blocked]', { exact: false })).toHaveCount(0);

		const expectDownload = async (action: () => Promise<void>) => {
			const pending = page.waitForEvent('download');
			await action();
			const download = await pending;
			expect(download.suggestedFilename()).toBe(artifactPath);
		};
		await expectDownload(() => markdownLink.click());
		await expectDownload(() => page.locator(`button[title="下载 ${artifactPath}"]`).click());

		await page.getByRole('button', { name: '产物', exact: true }).click();
		const panelName = page.locator(`span[title="${artifactPath}"]`);
		await expect(panelName).toBeVisible();
		await expect(panelName).toHaveCSS('white-space', 'normal');
		await expectDownload(() => panelName.locator('..').getByRole('button').click());
		expect(requestedPaths).toEqual([artifactPath, artifactPath, artifactPath]);
	} finally {
		await deleteSession(context, fixture);
	}
});
