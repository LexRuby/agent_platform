const ARTIFACT_EXTENSIONS = /\.(?:html?|json|md|csv|xlsx?|docx?|pdf)$/i;
const IMAGE_EXTENSIONS = /\.(?:png|jpe?g|gif|webp|svg)$/i;
const PATH_CHARACTER_CLASS = '\\w\\u3000-\\u303f\\u3400-\\u9fff\\uff00-\\uffef./-';
const MARKDOWN_LINK_PATTERN = /\[[^\]]*\]\(([^)]+)\)/g;

// 只允许当前工作区相对路径，防止消息文本把预览或下载引导到其他文件。
function safeRelativePath(candidate: string): string | null {
	const path = candidate.replace(/^\.\//, '').replace(/[.,;:：，。；、)）\]}]+$/, '');
	if (!path || path.length > 240 || path.startsWith('/') || path.includes('..')) return null;
	if (path.includes('://') || path.includes('\\')) return null;
	return path;
}

/** Validate a file link before treating it as a downloadable workspace artifact. */
export function safeMessageArtifactPath(candidate: string): string | null {
	const path = safeRelativePath(candidate);
	return path && ARTIFACT_EXTENSIONS.test(path) ? path : null;
}

/** Extract safe, relative deliverable names mentioned in assistant text. */
export function extractMessageArtifacts(text: string): string[] {
	const seen = new Set<string>();
	const addCandidate = (candidate: string) => {
		const path = safeMessageArtifactPath(candidate.trim());
		if (path) seen.add(path);
	};
	for (const match of text.matchAll(MARKDOWN_LINK_PATTERN)) addCandidate(match[1]);
	const candidates = text.match(
		new RegExp(`[${PATH_CHARACTER_CLASS}]+\\.(?:html?|json|md|csv|xlsx?|docx?|pdf)\\b`, 'gi'),
	) ?? [];
	for (const candidate of candidates) addCandidate(candidate);
	return [...seen];
}

export function extractMessageImages(text: string): string[] {
	const seen = new Set<string>();
	const braced = text.match(new RegExp(`[${PATH_CHARACTER_CLASS}]+\\.\\{[^{}]{1,80}\\}`, 'g')) ?? [];
	for (const candidate of braced) {
		const match = candidate.match(/^(.+)\.\{([^{}]+)\}$/);
		if (!match) continue;
		const extensions = match[2].split(',').map((item) => item.trim().toLowerCase());
		const extension = extensions.includes('png') ? 'png' : extensions.includes('svg') ? 'svg' : null;
		if (!extension) continue;
		const path = safeRelativePath(`${match[1]}.${extension}`);
		if (path && IMAGE_EXTENSIONS.test(path)) seen.add(path);
	}
	const direct = text.match(
		new RegExp(`[${PATH_CHARACTER_CLASS}]+\\.(?:png|jpe?g|gif|webp|svg)\\b`, 'gi'),
	) ?? [];
	for (const candidate of direct) {
		const path = safeRelativePath(candidate);
		if (path && IMAGE_EXTENSIONS.test(path)) seen.add(path);
	}
	return [...seen].slice(0, 24);
}
