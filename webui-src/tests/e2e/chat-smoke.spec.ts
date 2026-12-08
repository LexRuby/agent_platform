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
