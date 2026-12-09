import { ReplyFinishedReason } from '@agentscope-ai/agentscope/event';
import {
	type ContentBlock,
	getContentBlocks,
	type Msg,
	type TextBlock,
	type ToolCallBlock,
} from '@agentscope-ai/agentscope/message';
import { AlertTriangle, Download, FileJson, FileText, KeyRound, Play, TriangleAlert } from 'lucide-react';
import React, { useEffect, useMemo, useState } from 'react';

import { Button } from '../ui/button';
import { workspaceApi } from '@/api/workspace';
import {
        ASMessageBubble,
        TeamHintCompactContext,
} from '@/components/chat/ASMessageBubble.tsx';
import { ConfirmCard } from '@/components/chat/ConfirmCard.tsx';
import { FlipCard } from '@/components/chat/FlipCard.tsx';
import { MessageImageGallery } from '@/components/chat/MessageImageGallery.tsx';
import { TextInput } from '@/components/chat/TextInput.tsx';
import { WorkingDirectoryDialog } from '@/components/dialog/WorkingDirectoryDialog';
import { Alert, AlertAction, AlertDescription, AlertTitle } from '@/components/ui/alert.tsx';
import {
	MessageScroller,
	MessageScrollerButton,
	MessageScrollerContent,
	MessageScrollerItem,
	MessageScrollerProvider,
	MessageScrollerViewport,
} from '@/components/ui/message-scroller.tsx';
import { Spinner } from '@/components/ui/spinner';
import type { ReplyPhase } from '@/hooks/useMessages';
import { useTranslation } from '@/i18n/useI18n';
import { cn } from '@/lib/utils';
import type { AgentQuickTask } from '@/utils/agentTasks';
import { extractMessageArtifacts } from '@/utils/messageArtifacts';
import { uuid } from '@/utils/uuid';

/** How long a load may run before it is worth showing a spinner. */
const SPINNER_DELAY_MS = 150;

interface ChatContentProps {
	msgs: Msg[];
	/**
	 * Whether the history for the currently selected session is still on
	 * the wire. Takes precedence over {@link msgs}, which still holds the
	 * *previous* session's messages until the fetch effect clears them.
	 */
	loading?: boolean;
	/**
	 * Reply lifecycle phase from ``useMessages`` — forwarded to
	 * ``TextInput`` so the single send / stop button can pick its
	 * icon, tooltip, disabled state and click handler from one source.
	 */
	phase: ReplyPhase;
	disabled: boolean;
	onSend: (content: ContentBlock[]) => void;
	onUserConfirm: (
		toolCall: ToolCallBlock,
		confirm: boolean,
		replyId: string,
		rules?: ToolCallBlock['suggested_rules'],
	) => Promise<void>;
	autoComplete?: (input: string) => string | null;
	className?: string;
	/** Called when the user clicks the stop button. */
	onInterrupt?: () => void;
	/**
	 * 任意位置重新对话（2026-09-08 v3）：以某条历史消息为锚点截断。
	 * 仅在会话空闲（phase === 'idle'）时传入，运行中气泡不显示按钮。
	 */
	onTruncateAt?: (messageId: string) => void;
	/**
	 * 继续（wake，2026-09-08 v3）：从当前状态继续推理。空闲且有
	 * 历史时在输入区 header 显示「继续」按钮（团队/普通会话通用）。
	 */
	onResume?: () => void;
	/**
	 * Optional content pinned at the bottom of the chat — between the
	 * message scroll area and the text input (e.g. pending subagent HITL
	 * cards on a team leader's view). Rendered below the conversation so
	 * a pending confirmation sits next to the input, where the user is
	 * looking, rather than scrolled off the top.
	 */
	footerSlot?: React.ReactNode;
	/** @see TextInputProps.allowedInputTypes */
	allowedInputTypes: string[];
	/** @see TextInputProps.fileProcessor */
	fileProcessor: (file: File) => Promise<ContentBlock | null>;
	/** Agent owning the open session — drives the directory picker. */
	agentId: string | null;
	/** 主理会话传 true：团队 hint 消息渲染为紧凑单行（详情在右栏）。 */
	compactTeamHints?: boolean;
	/** The open session, whose working directory the picker edits. */
	sessionId: string | null;
	/** Current working directory, relative to the workspace root. */
	cwd: string | null;
	/** Human-readable project name shown instead of a server path. */
	projectName: string;
	/** Persists a new working directory. */
	onCwdChange: (cwd: string | null) => void | Promise<void>;
	/** True when chatting is blocked because the account has no usable model. */
	modelUnavailable?: boolean;
	/** Opens the model-credential setup flow. */
	onConfigureModel?: () => void;
	/** Shows bounded-batch export actions for the patent extraction agent. */
	batchMode?: boolean;
	/** Optional primary action shown on an empty session, requiring no typed query. */
	quickAction?: AgentQuickTask | null;
	/** Changes when a workspace tool writes or rebuilds an artifact. */
	artifactRevision?: number;
}

const ChatContentComponent: React.FC<ChatContentProps> = ({
	msgs,
	loading = false,
	phase,
	disabled,
	onSend,
	onUserConfirm,
	autoComplete,
	className,
	onInterrupt,
	onTruncateAt,
	onResume,
	footerSlot,
	allowedInputTypes,
	fileProcessor,
	agentId,
	compactTeamHints = false,
	sessionId,
	cwd,
	projectName,
	onCwdChange,
	modelUnavailable = false,
	onConfigureModel,
	batchMode = false,
	quickAction = null,
	artifactRevision = 0,
}) => {
	const { t } = useTranslation();
	// Only a session that finished loading with nothing in it is empty.
	// Treating "no messages yet" as empty would flash the greeting over
	// every session that does have history.
	const isEmpty = !loading && msgs.length === 0;

	// A spinner that appears and vanishes inside a couple of frames reads
	// as a flicker, not as feedback — so hold it back until the load has
	// gone on long enough to be worth reporting. The gap renders blank,
	// which is invisible at this duration.
	const [showSpinner, setShowSpinner] = useState(false);
	const [downloadingArtifact, setDownloadingArtifact] = useState<string | null>(null);
	const [artifactError, setArtifactError] = useState<string | null>(null);
	useEffect(() => {
		if (!loading) {
			setShowSpinner(false);
			return;
		}
		const timer = setTimeout(() => setShowSpinner(true), SPINNER_DELAY_MS);
		return () => clearTimeout(timer);
	}, [loading]);

	const toConfirmedToolCalls = useMemo(() => {
		if (msgs.length === 0) return [];

		const lastMsg = msgs[msgs.length - 1];
		return getContentBlocks(lastMsg, 'tool_call')
			.filter((tc) => tc.state === 'asking')
			.map((tc) => ({ replyId: lastMsg.id, toolCall: tc }));
	}, [msgs]);

	const batchAssistantText = useMemo(
		() => msgs
			.filter((message) => message.role === 'assistant')
			.flatMap((message) => getContentBlocks(message, 'text'))
			.map((block) => block.text)
			.join('\n\n'),
		[msgs],
	);
	const batchAssistantResults = useMemo(
		() => batchAssistantText.split(/\n\n+/).filter(Boolean).map((text) => {
			try {
				return JSON.parse(text);
			} catch {
				return text;
			}
		}),
		[batchAssistantText],
	);

	const downloadBatch = (format: 'json' | 'md') => {
		const body = format === 'json'
			? JSON.stringify({ results: batchAssistantResults }, null, 2)
			: batchAssistantText;
		const blob = new Blob([body], { type: format === 'json' ? 'application/json' : 'text/markdown' });
		const url = URL.createObjectURL(blob);
		const anchor = document.createElement('a');
		anchor.href = url;
		anchor.download = `patent-extraction-result.${format}`;
		anchor.click();
		URL.revokeObjectURL(url);
	};

	const downloadArtifact = async (path: string) => {
		if (!agentId || !sessionId) return;
		setDownloadingArtifact(path);
		setArtifactError(null);
		try {
			await workspaceApi.download(agentId, sessionId, path);
		} catch {
			setArtifactError(`无法下载 ${path}，请确认文件仍在当前会话工作区内。`);
		} finally {
			setDownloadingArtifact(null);
		}
	};

	// On an empty session the prompt and the input centre together, so every box
	// down to the message list shrinks to its content instead of filling.
	return (
		<TeamHintCompactContext.Provider value={compactTeamHints}>
		<div
			className={cn(
				'flex flex-col h-full w-full items-center gap-4',
				isEmpty && 'justify-center',
				className,
			)}
		>
			{loading ? (
				<div className="flex flex-1 w-full items-center justify-center">
					{showSpinner ? <Spinner className="size-5 text-muted-foreground" /> : null}
				</div>
			) : isEmpty ? (
				<div className="flex flex-col items-center gap-4 px-4">
					<span className="text-center text-4xl font-light tracking-[-0.035em] text-foreground mb-2">
						{t('chat.greeting')}
					</span>
					{quickAction && (
						<div className="flex max-w-lg flex-col items-center gap-2">
							<Button
								variant="outline"
								disabled={disabled || phase !== 'idle'}
								onClick={() => onSend([{
									id: uuid(),
									type: 'text',
									text: quickAction.prompt,
									created_at: new Date().toISOString(),
									finished_at: new Date().toISOString(),
								} as TextBlock])}
							>
								<Play className="size-4" />
								{quickAction.label}
							</Button>
							<span className="text-center text-xs leading-5 text-muted-foreground">
								{quickAction.description}
							</span>
						</div>
					)}
				</div>
			) : (
				<MessageScrollerProvider autoScroll={true} defaultScrollPosition={'end'}>
					<MessageScroller>
						<MessageScrollerViewport>
							<MessageScrollerContent>
								{msgs.map((message) => (
									<MessageScrollerItem key={message.id} messageId={message.id}>
									<ASMessageBubble
											key={message.id}
											message={message}
											onUserConfirm={onUserConfirm}
											/* 运行中隐藏「从这里重开」：截断必须等会话空闲 */
											onTruncateAt={
												phase === 'idle' ? onTruncateAt : undefined
											}
											onArtifactDownload={
												message.role === 'assistant' ? downloadArtifact : undefined
											}
										/>
									{message.role === 'assistant' && agentId && sessionId && (() => {
										const text = getContentBlocks(message, 'text')
											.map((block) => block.text)
											.join('\n');
										const artifacts = extractMessageArtifacts(text);
										return (
											<div className="mt-1 flex w-full min-w-0 flex-col gap-1.5 px-2">
												<MessageImageGallery
												agentId={agentId}
												sessionId={sessionId}
												text={text}
												artifactRevision={artifactRevision}
												disabled={disabled || phase !== 'idle'}
												onOptimize={(path, title, instruction) => onSend([{
													id: uuid(),
													type: 'text',
													text: `请使用 refine_patent_figure 只优化${title}，不要重绘或改动其他附图，并在完成后同步重建同一份 DOCX。图片路径：${path}。优化要求：${instruction}`,
													created_at: new Date().toISOString(),
													finished_at: new Date().toISOString(),
												} as TextBlock])}
											/>
												<div className="flex flex-wrap gap-1.5">
													{artifacts.map((path) => (
														<Button
															key={path}
															variant="outline"
															size="xs"
															className="h-auto max-w-full justify-start whitespace-normal py-1.5 text-left"
															disabled={downloadingArtifact === path}
															onClick={() => void downloadArtifact(path)}
															title={`下载 ${path}`}
														>
															<FileText className="size-3.5 shrink-0" />
															<span className="min-w-0 whitespace-normal break-all">{path}</span>
															<Download className="size-3 shrink-0" />
														</Button>
													))}
												</div>
											</div>
										);
									})()}
									</MessageScrollerItem>
								))}
								{msgs.length > 0 &&
									msgs[msgs.length - 1].finished_reason ===
										ReplyFinishedReason.EXCEED_MAX_ITERS &&
									phase === 'idle' && (
										<Alert
											variant={'default'}
											className="border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-50"
										>
											<TriangleAlert />
											<AlertTitle>
												{t('chat.maxItersExceeded.title')}
											</AlertTitle>
											<AlertDescription>
												{t('chat.maxItersExceeded.description')}
											</AlertDescription>
											<AlertAction>
												<Button
													size={'xs'}
													onClick={() => {
														onSend([
															{
																id: uuid(),
																type: 'text',
																text: t(
																	'chat.maxItersExceeded.continue',
																),
																created_at:
																	new Date().toISOString(),
																finished_at:
																	new Date().toISOString(),
															} as TextBlock,
														]);
													}}
												>
													{t('chat.maxItersExceeded.continue')}
												</Button>
											</AlertAction>
										</Alert>
									)}
							</MessageScrollerContent>
						</MessageScrollerViewport>
						<MessageScrollerButton className="rounded-full" />
					</MessageScroller>
				</MessageScrollerProvider>
			)}

			{loading ? null : (
				<div className="relative min-w-full max-w-full w-full">
					{batchMode && batchAssistantText && (
						<div className="mb-2 flex justify-end gap-1.5">
							<Button variant="outline" size="xs" onClick={() => downloadBatch('json')} title="下载 JSON">
								<FileJson className="size-3.5" /> JSON
							</Button>
							<Button variant="outline" size="xs" onClick={() => downloadBatch('md')} title="下载 Markdown">
								<Download className="size-3.5" /> Markdown
							</Button>
						</div>
					)}
					{artifactError && (
						<div className="mb-2 text-right text-xs text-destructive">{artifactError}</div>
					)}
					{modelUnavailable ? (
						<Alert className="mb-2 border-amber-200 bg-amber-50 text-amber-950 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-50">
							<KeyRound />
							<AlertTitle>{t('chat.noModel.title')}</AlertTitle>
							<AlertDescription>{t('chat.noModel.description')}</AlertDescription>
							<AlertAction>
								<Button size="sm" onClick={onConfigureModel}>
									{t('chat.noModel.action')}
								</Button>
							</AlertAction>
						</Alert>
					) : null}
					<FlipCard
						visible={toConfirmedToolCalls.length > 0 || footerSlot !== null}
						className="absolute bottom-full left-0 right-0 mb-2 z-50"
					>
						{toConfirmedToolCalls.length > 0 ? (
							<div className="space-y-1.5">
								{/* 等待权限确认引导（2026-09-09 用户反馈"卡住了
								    吗"）：会话停在权限确认时，新消息会失败——
								    明确告知处理方式，避免误判为故障 */}
								<div className="flex items-start gap-1.5 rounded-md border border-amber-300 bg-amber-50 px-2 py-1.5 text-[11px] leading-relaxed text-amber-700">
									<AlertTriangle className="mt-0.5 size-3 shrink-0" />
									<span>{t('chat.waitingConfirmHint')}</span>
								</div>
								<ConfirmCard
									key={`${toConfirmedToolCalls[0].replyId}:${toConfirmedToolCalls[0].toolCall.id}`}
									toolCall={toConfirmedToolCalls[0].toolCall}
									onUserConfirm={(confirm, rules) =>
										onUserConfirm(
											toConfirmedToolCalls[0].toolCall,
											confirm,
											toConfirmedToolCalls[0].replyId,
											rules,
										)
									}
								/>
							</div>
						) : (
							footerSlot
						)}
					</FlipCard>
					{/* Concentric radii: the pill stays rounded-[28px] on all four
				    corners and floats on this surface, whose own radius is
				    28 + the 4px padding. Matching them is what keeps the two
				    edges parallel — a plain rectangle here would show the
				    pill's corners cutting into it. */}
					<TextInput
						className="min-w-full max-w-full w-full rounded-[32px] bg-muted p-1"
						onSend={onSend}
						disabled={disabled}
						autoComplete={autoComplete}
						allowedInputTypes={allowedInputTypes}
						fileProcessor={fileProcessor}
						phase={phase}
						onInterrupt={onInterrupt}
						headerSlot={
							<div className="flex w-full items-center justify-between px-2 py-1 text-sm text-muted-foreground">
								<div className="flex items-center gap-1">
									<WorkingDirectoryDialog
										agentId={agentId}
										sessionId={sessionId}
										value={cwd}
										projectName={projectName}
										onChange={onCwdChange}
									/>
									{/* 继续（2026-09-08 v3）：wake 语义，从当前
									    状态接着推理；空闲且有历史才显示 */}
									{onResume && phase === 'idle' && msgs.length > 0 && (
										<Button
											variant="ghost"
											size="sm"
											className="h-6 gap-1 px-2 text-xs"
											title={t('chat.resumeTooltip')}
											onClick={onResume}
										>
											<Play className="size-3" />
											{t('chat.resume')}
										</Button>
									)}
								</div>
							</div>
						}
					/>
				</div>
			)}
		</div>
		</TeamHintCompactContext.Provider>
	);
};

export const ChatContent = React.memo(ChatContentComponent);
