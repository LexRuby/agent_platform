export interface AgentQuickTask {
	label: string;
	description: string;
	prompt: string;
}

/** Default, no-input tasks for agents that have a well-defined primary action. */
export function getAgentQuickTask(agentName: string): AgentQuickTask | null {
	if (agentName === '专利权利要求智能体') {
		return {
			label: '生成权利要求书',
			description: '自动读取当前工作区材料；没有技术材料时会先提示补充，不会编造方案。',
			prompt:
				'请直接执行默认任务：读取当前工作区内与技术交底、技术方案、Final_result 或 result 相关的材料，' +
				'起草完整的中国专利权利要求书，并将 Markdown 文件保存到 outputs 目录。' +
				'先检查材料；如果没有任何技术材料，不要编造，请明确告诉我需要补充哪些内容。',
		};
	}
	return null;
}
