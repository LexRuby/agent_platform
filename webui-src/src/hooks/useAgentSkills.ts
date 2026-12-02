import { useEffect, useState } from 'react';

import { agentSkillsApi, type AgentSkill } from '@/api';

/**
 * 拉取某个 agent 的「已注册技能 + 内置能力」清单（只读）。
 *
 * @param agentId - 目标 agent id；为 null 时清空并停止拉取。
 */
export function useAgentSkills(agentId: string | null) {
    const [skills, setSkills] = useState<AgentSkill[]>([]);
    const [agentName, setAgentName] = useState('');
    const [loading, setLoading] = useState(false);

    useEffect(() => {
        if (!agentId) {
            setSkills([]);
            setAgentName('');
            setLoading(false);
            return;
        }
        let cancelled = false;
        setLoading(true);
        agentSkillsApi
            .list(agentId)
            .then((res) => {
                if (cancelled) return;
                setSkills(res.skills);
                setAgentName(res.agent_name);
            })
            .catch(() => {
                if (!cancelled) setSkills([]);
            })
            .finally(() => {
                if (!cancelled) setLoading(false);
            });
        return () => {
            cancelled = true;
        };
    }, [agentId]);

    return { skills, agentName, loading };
}
