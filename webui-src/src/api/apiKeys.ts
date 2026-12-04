import { client } from './client';

export interface AccountApiKey {
	id: string;
	name: string;
	description: string;
	created_at: string;
	expires_at: string | null;
	last_used_at: string | null;
	use_count: number;
	status: 'active' | 'expired';
}

export interface CreatedAccountApiKey extends AccountApiKey {
	token: string;
	auth: string;
}

export interface CreateApiKeyRequest {
	name: string;
	description: string;
	expires_in_days: number | null;
}

export interface ApiKeyAuditEvent {
	action: 'created' | 'updated' | 'revealed' | 'revoked';
	key_id: string;
	created_at: string;
}

export const apiKeyApi = {
	list: () => client.get<{ keys: AccountApiKey[] }>('/agent-share/api-keys'),

	create: (payload?: CreateApiKeyRequest) =>
		client.post<CreatedAccountApiKey>('/agent-share/api-keys', payload),

	revoke: (keyId: string) =>
		client.delete<{ ok: boolean }>(`/agent-share/api-keys/${keyId}`),

	reveal: (keyId: string) =>
		client.post<{ token: string; auth: string }>(
			`/agent-share/api-keys/${keyId}/reveal`,
			undefined,
		),

	audit: () =>
		client.get<{ events: ApiKeyAuditEvent[] }>('/agent-share/api-keys/audit'),
};
