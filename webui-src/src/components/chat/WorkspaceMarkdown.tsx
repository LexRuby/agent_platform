import type { ComponentProps, MouseEvent } from 'react';
import { defaultRehypePlugins } from 'streamdown';

import { Markdown } from '@/components/markdown';
import { safeMessageArtifactPath } from '@/utils/messageArtifacts';

const WORKSPACE_LINK_ORIGIN = 'https://workspace-artifact.invalid';

// Streamdown blocks path-relative links unless they can be resolved against an
// origin. The placeholder origin is only used during Markdown sanitization;
// clicks are handled locally and never navigate to it.
const harden = defaultRehypePlugins.harden as unknown as [
	unknown,
	Record<string, unknown>,
];
const WORKSPACE_REHYPE_PLUGINS = Object.values({
	...defaultRehypePlugins,
	harden: [
		harden[0],
		{ ...harden[1], defaultOrigin: WORKSPACE_LINK_ORIGIN },
	] as unknown as typeof defaultRehypePlugins.harden,
});

interface WorkspaceMarkdownProps extends ComponentProps<typeof Markdown> {
	onArtifactDownload: (path: string) => void;
}

/** Render assistant Markdown while routing relative artifact links to the workspace API. */
export function WorkspaceMarkdown({ onArtifactDownload, ...props }: WorkspaceMarkdownProps) {
	const handleClickCapture = (event: MouseEvent<HTMLDivElement>) => {
		if (!(event.target instanceof Element)) return;
		const anchor = event.target.closest('a');
		const href = anchor?.getAttribute('href');
		if (!href) return;
		try {
			const url = new URL(href, window.location.origin);
			if (url.origin !== window.location.origin && url.origin !== WORKSPACE_LINK_ORIGIN) return;
			const path = safeMessageArtifactPath(decodeURIComponent(url.pathname.replace(/^\/+/, '')));
			if (!path) return;
			event.preventDefault();
			event.stopPropagation();
			onArtifactDownload(path);
		} catch {
			// Malformed or non-workspace links retain Streamdown's normal behavior.
		}
	};

	return (
		<div onClickCapture={handleClickCapture}>
			<Markdown
				linkSafety={{ enabled: false }}
				rehypePlugins={WORKSPACE_REHYPE_PLUGINS}
				{...props}
			/>
		</div>
	);
}
