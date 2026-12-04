import { client } from './client';
import type {
        ChatPublicationConfig,
        MCPPublicationConfig,
        PublicationInfo,
        PublicationUsage,
        ShareInfo,
} from './types';

/**
 * 智能体共享（账号 → 智能体可见性，2026-09-07 共享 v1）。
 * 后端 RedisAgentSharePolicy 驱动官方 ResourceAccess 链路：
 * 被共享账号在 /agent/ 列表自动看到（editable=false 只读），
 * 这里只负责发布管理的增删查。
 *
 * 版本化发布（2026-09-08 v2）：发布 = 从版本快照复制出独立
 * 对外产品（可重命名）+ 共享——同一智能体的 v2/v3 可分别发布。
 *
 * 团队形态（2026-09-09）：blueprint=固定团队（快照图纸注入，按
 * 定义重建成员）| auto=自动组建（不注入名单，保留组队能力）。
 * 使用统计（发布者视角）：跨用户聚合大A及团队消耗，迭代决策输入。
 */
export const agentShareApi = {
        /** 我发布的智能体及可见性。 */
        mine: () => client.get<{ shares: ShareInfo[] }>('/agent-share/mine'),

        /** 发布/更新可见性（mode: private | users | public）。 */
        set: (agentId: string, mode: string, users: string[] = []) =>
                client.put<ShareInfo>(`/agent-share/${agentId}`, { mode, users }),

        /** 取消发布（恢复私有）。 */
        remove: (agentId: string) => client.delete(`/agent-share/${agentId}`),

        /** 版本化发布：版本快照 → 独立对外产品（重命名）+ 共享。 */
        publish: (
                agentId: string,
                version: number,
                displayName: string,
                mode: 'users' | 'public',
                users: string[] = [],
                teamMode: 'blueprint' | 'auto' = 'blueprint',
        ) =>
                client.post<PublicationInfo>('/agent-share/publish', {
                        agent_id: agentId,
                        version,
                        display_name: displayName,
                        mode,
                        users,
                        team_mode: teamMode,
                }),

        /** 我的发布物列表（对外产品 + 溯源信息）。 */
        publications: () =>
                client.get<{ publications: PublicationInfo[] }>('/agent-share/pubs'),

        /** 复用或签发当前账号的账户级 API Key，并返回完整 MCP 配置。 */
        createMcpConfig: (publishedId: string) =>
                client.post<MCPPublicationConfig>(
                        `/agent-share/mcp/${publishedId}/config`,
                        undefined,
                ),

        /** 预览直调示例，不签发或轮换已有凭证。 */
        getChatConfig: (publishedId: string) =>
                client.get<ChatPublicationConfig>(
                        `/agent-share/chat/${publishedId}/config`,
                        { issue: 'false' },
                        { silent: true },
                ),

        /** 复用或签发账户级 API Key，并返回 cURL/SSE 调用示例。 */
        createChatConfig: (publishedId: string) =>
                client.get<ChatPublicationConfig>(
                        `/agent-share/chat/${publishedId}/config`,
                ),

        /** 我的发布物使用统计（发布者视角：跨用户聚合「大A及团队」整体消耗）。 */
        publicationsUsage: (days: number = 30) =>
                client.get<{ publications: PublicationUsage[] }>(
                        `/agent-share/pubs/usage?days=${days}`,
                ),
};
