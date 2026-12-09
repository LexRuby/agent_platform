import { ImageOff, Loader2 } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';

import { workspaceApi } from '@/api/workspace';
import { Button } from '@/components/ui/button';
import {
	Dialog,
	DialogContent,
	DialogHeader,
	DialogTitle,
} from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/textarea';
import { extractMessageArtifacts, extractMessageImages } from '@/utils/messageArtifacts';

interface MessageImageGalleryProps {
	agentId: string;
	sessionId: string;
	text: string;
	artifactRevision: number;
	disabled: boolean;
	onOptimize: (path: string, title: string, instruction: string) => void;
}

function imageTitle(path: string): string {
	const filename = path.split('/').pop() || path;
	const match = filename.match(/_fig(\d+)_(.+)\.[^.]+$/i);
	if (match) return `图${match[1]} ${match[2]}`;
	return filename.replace(/\.[^.]+$/, '');
}

export function MessageImageGallery({ agentId, sessionId, text, artifactRevision, disabled, onOptimize }: MessageImageGalleryProps) {
	const paths = useMemo(() => extractMessageImages(text), [text]);
	const manifestPaths = useMemo(
		() => extractMessageArtifacts(text).filter((path) => path.endsWith('/figure_manifest.json')),
		[text],
	);
	const [urls, setUrls] = useState<Record<string, string>>({});
	const [failed, setFailed] = useState<string[]>([]);
	const [selectedPath, setSelectedPath] = useState<string | null>(null);
	const [optimizePath, setOptimizePath] = useState<string | null>(null);
	const [instruction, setInstruction] = useState('');

	useEffect(() => {
		let cancelled = false;
		// 60 秒文件令牌只用于取回 Blob；历史预览使用对象 URL，并随会话或产物版本释放。
		const createdUrls: string[] = [];
		setUrls({});
		setFailed([]);
		setSelectedPath(null);
		const load = async () => {
			for (const path of paths) {
				try {
					const blob = await workspaceApi.fetchFile(agentId, sessionId, path);
					const url = URL.createObjectURL(blob);
					createdUrls.push(url);
					if (cancelled) URL.revokeObjectURL(url);
					else setUrls((current) => ({ ...current, [path]: url }));
				} catch {
					if (!cancelled) setFailed((current) => [...current, path]);
				}
			}
		};
		void load();
		return () => {
			cancelled = true;
			for (const url of createdUrls) URL.revokeObjectURL(url);
		};
	}, [agentId, sessionId, paths, artifactRevision]);

	if (paths.length === 0) return null;
	const selectedUrl = selectedPath ? urls[selectedPath] : null;

	return (
		<div className="mt-3 flex w-full min-w-0 flex-col gap-3" data-testid="message-image-gallery">
			{manifestPaths.length > 0 && (
				<div className="flex flex-wrap items-center gap-2 rounded-lg border bg-muted/30 px-3 py-2 text-xs">
					<span className="font-medium">纯黑白 · 专利递交</span>
					<span className="text-muted-foreground">可逐图优化，每次修改都会同步更新 DOCX</span>
				</div>
			)}
			{paths.map((path) => {
				const url = urls[path];
				const title = imageTitle(path);
				return (
					<figure key={path} className="w-full min-w-0 overflow-hidden rounded-xl border bg-card">
						{url ? (
							<button
								type="button"
								className="block w-full cursor-zoom-in bg-white p-2"
								onClick={() => setSelectedPath(path)}
								aria-label={`放大${title}`}
							>
								<img src={url} alt={title} className="h-auto w-full object-contain" loading="eager" />
							</button>
						) : (
							<div className="flex min-h-24 items-center justify-center gap-2 bg-muted/40 text-xs text-muted-foreground">
								{failed.includes(path) ? <ImageOff className="size-4" /> : <Loader2 className="size-4 animate-spin" />}
								{failed.includes(path) ? '图片暂时无法读取，请从产物面板下载' : '正在加载图片…'}
							</div>
						)}
						<figcaption className="flex items-center justify-between gap-3 border-t px-3 py-2 text-xs text-muted-foreground">
							<span className="min-w-0 flex-1 text-left">{title}</span>
							<Button
								variant="outline"
								size="xs"
								disabled={disabled}
								onClick={() => {
									setOptimizePath(path);
									setInstruction('');
								}}
							>
								优化此图
							</Button>
						</figcaption>
					</figure>
				);
			})}
			<Dialog open={selectedPath !== null} onOpenChange={(open) => !open && setSelectedPath(null)}>
				<DialogContent className="flex h-[92vh] w-[96vw] max-w-[96vw] flex-col sm:max-w-[96vw]">
					<DialogHeader>
						<DialogTitle>{selectedPath ? imageTitle(selectedPath) : '附图预览'}</DialogTitle>
					</DialogHeader>
					<div className="flex min-h-0 flex-1 items-center justify-center overflow-auto rounded-lg bg-white p-2">
						{selectedUrl && (
							<img
								src={selectedUrl}
								alt={selectedPath ? imageTitle(selectedPath) : '附图预览'}
								className="max-h-full max-w-full object-contain"
							/>
						)}
					</div>
				</DialogContent>
			</Dialog>
			<Dialog open={optimizePath !== null} onOpenChange={(open) => !open && setOptimizePath(null)}>
				<DialogContent className="sm:max-w-lg">
					<DialogHeader>
						<DialogTitle>{optimizePath ? `优化${imageTitle(optimizePath)}` : '优化附图'}</DialogTitle>
					</DialogHeader>
					<div className="text-xs text-muted-foreground">
						只修改当前图，其他附图保持不变，并自动同步最终 DOCX。
					</div>
					<Textarea
						value={instruction}
						onChange={(event) => setInstruction(event.target.value)}
						placeholder="例如：将第三个节点拆成数据校验和异常处理两个节点，保持其余结构不变。"
						className="min-h-32"
						autoFocus
					/>
					<div className="flex justify-end">
						<Button
							disabled={disabled || !instruction.trim() || !optimizePath}
							onClick={() => {
								if (!optimizePath || !instruction.trim()) return;
								onOptimize(optimizePath, imageTitle(optimizePath), instruction.trim());
								setOptimizePath(null);
							}}
						>
							发送优化要求
						</Button>
					</div>
				</DialogContent>
			</Dialog>
		</div>
	);
}
