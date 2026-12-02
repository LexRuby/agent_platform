/**
 * Agent 级技能查看 API（仅浏览）。
 *
 * 对应后端 app/agent_skills.py 的 GET /agent/{agent_id}/skills。
 * 返回该 agent「已注册技能包 + 内置能力」的统一清单。
 */
import { client } from './client';

export interface AgentSkill {
    id: string;
    name: string;
    description: string;
    markdown: string | null;
    tags: string[];
    /** registered = 注册技能包；builtin = 内置能力（profile 工具）。 */
    source: 'registered' | 'builtin';
    category: string;
}

export interface AgentSkillsResponse {
    agent_id: string;
    agent_name: string;
    skills: AgentSkill[];
    notes: string[];
}

export const agentSkillsApi = {
    list: (agentId: string) =>
        client.get<AgentSkillsResponse>(`/agent/${agentId}/skills`),
};
