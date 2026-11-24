import { client } from './client';

/** 分组结构：groups 即组间顺序，members[group] 即组内顺序（agent_id 数组）。 */
export interface AgentGroupState {
	groups: string[];
	members: Record<string, string[]>;
}

export const agentGroupApi = {
	list: () => client.get<AgentGroupState>('/agent-groups'),

	create: (name: string) =>
		client.post<AgentGroupState>('/agent-groups', { name }),

	rename: (name: string, newName: string) =>
		client.patch<AgentGroupState>(`/agent-groups/${encodeURIComponent(name)}`, {
			name: newName,
		}),

	remove: (name: string) =>
		client.delete<AgentGroupState>(`/agent-groups/${encodeURIComponent(name)}`),

	setOrder: (groups: string[]) =>
		client.put<AgentGroupState>('/agent-groups/order', { groups }),

	setMembers: (name: string, agentIds: string[]) =>
		client.put<AgentGroupState>(
			`/agent-groups/${encodeURIComponent(name)}/members`,
			{ agent_ids: agentIds },
		),

	/** 把 agent 移到某个分组（group 为 null 表示移出分组）。 */
	assign: (agentId: string, group: string | null) =>
		client.put<AgentGroupState>(`/agents/${agentId}/group`, { group }),
};
