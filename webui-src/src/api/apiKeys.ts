import { client } from './client';

export interface AccountApiKey {
	id: string;
	created_at: string;
}

export interface CreatedAccountApiKey extends AccountApiKey {
	token: string;
	auth: string;
}

export const apiKeyApi = {
	list: () => client.get<{ keys: AccountApiKey[] }>('/agent-share/api-keys'),

	create: () => client.post<CreatedAccountApiKey>('/agent-share/api-keys'),

	revoke: (keyId: string) =>
		client.delete<{ ok: boolean }>(`/agent-share/api-keys/${keyId}`),

	reveal: (keyId: string) =>
		client.post<{ token: string; auth: string }>(
			`/agent-share/api-keys/${keyId}/reveal`,
			undefined,
		),
};
