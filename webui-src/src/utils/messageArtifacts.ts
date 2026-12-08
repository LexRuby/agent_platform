const ARTIFACT_EXTENSIONS = /\.(?:html?|json|md|csv|xlsx?|docx?|pdf)$/i;
const IMAGE_EXTENSIONS = /\.(?:png|jpe?g|gif|webp|svg)$/i;

// 只允许当前工作区相对路径，防止消息文本把预览或下载引导到其他文件。
function safeRelativePath(candidate: string): string | null {
	const path = candidate.replace(/^\.\//, '').replace(/[.,;:：，。；、)）\]}]+$/, '');
	if (!path || path.length > 240 || path.startsWith('/') || path.includes('..')) return null;
	return path;
}

/** Extract safe, relative deliverable names mentioned in assistant text. */
export function extractMessageArtifacts(text: string): string[] {
	const candidates = text.match(/[\w\u3400-\u9fff./-]+\.(?:html?|json|md|csv|xlsx?|docx?|pdf)\b/gi) ?? [];
	const seen = new Set<string>();
	for (const candidate of candidates) {
		const path = safeRelativePath(candidate);
		if (path && ARTIFACT_EXTENSIONS.test(path)) seen.add(path);
	}
	return [...seen];
}

export function extractMessageImages(text: string): string[] {
	const seen = new Set<string>();
	const braced = text.match(/[\w\u3400-\u9fff./-]+\.\{[^{}]{1,80}\}/g) ?? [];
	for (const candidate of braced) {
		const match = candidate.match(/^(.+)\.\{([^{}]+)\}$/);
		if (!match) continue;
		const extensions = match[2].split(',').map((item) => item.trim().toLowerCase());
		const extension = extensions.includes('png') ? 'png' : extensions.includes('svg') ? 'svg' : null;
		if (!extension) continue;
		const path = safeRelativePath(`${match[1]}.${extension}`);
		if (path && IMAGE_EXTENSIONS.test(path)) seen.add(path);
	}
	const direct = text.match(/[\w\u3400-\u9fff./-]+\.(?:png|jpe?g|gif|webp|svg)\b/gi) ?? [];
	for (const candidate of direct) {
		const path = safeRelativePath(candidate);
		if (path && IMAGE_EXTENSIONS.test(path)) seen.add(path);
	}
	return [...seen].slice(0, 24);
}
