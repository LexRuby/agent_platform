import {
	Check,
	Copy,
	Ellipsis,
	Globe,
	History,
	Pencil,
	Plus,
	Rocket,
	Settings2,
	Share2,
	Trash2,
	UserPlus,
	Users,
	X,
	Activity,
	Terminal,
	Wrench,
} from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';

import { agentApi, agentShareApi, agentVersionApi } from '@/api';
import type {
	AgentView,
	AgentCapabilities,
	AgentObservationSummary,
	PublicationInfo,
	PublicationUsage,
	ShareInfo,
} from '@/api';
import type { VersionBrief } from '@/api/agentVersion';
import { getUserId } from '@/api/client';
import { AgentDialog } from '@/components/dialog/AgentDialog';
import { AgentVersionDialog } from '@/components/dialog/AgentVersionDialog';
import { DeleteDialog } from '@/components/dialog/DeleteDialog';
import { EditAgentDialog } from '@/components/dialog/EditAgentDialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
	Dialog,
	DialogContent,
	DialogDescription,
	DialogFooter,
	DialogHeader,
	DialogTitle,
} from '@/components/ui/dialog';
import {
	DropdownMenu,
	DropdownMenuContent,
	DropdownMenuItem,
	DropdownMenuSeparator,
	DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group';
import {
	Select,
	SelectContent,
	SelectItem,
	SelectTrigger,
	SelectValue,
} from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import {
	Table,
	TableBody,
	TableCell,
	TableHead,
	TableHeader,
	TableRow,
} from '@/components/ui/table';
import { cn } from '@/lib/utils';
import { copyToClipboard, formatNumber } from '@/utils/common';

type ShareMode = 'private' | 'users' | 'public';

function CapabilitiesDialog({
	agent,
	onClose,
}: {
	agent: AgentView | null;
	onClose: () => void;
}) {
	const { t } = useTranslation();
	const [capabilities, setCapabilities] = useState<AgentCapabilities | null>(null);
	const [observations, setObservations] = useState<AgentObservationSummary | null>(null);

	useEffect(() => {
		setCapabilities(null);
		setObservations(null);
		if (!agent) return;
		void Promise.all([
			agentApi.capabilities(agent.id),
			agentApi.observations(agent.id),
		]).then(([capabilityData, observationData]) => {
			setCapabilities(capabilityData);
			setObservations(observationData);
		});
	}, [agent]);

	return (
		<Dialog open={agent !== null} onOpenChange={(open) => !open && onClose()}>
			<DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
				<DialogHeader>
					<DialogTitle>{t('account.capabilities-title')}</DialogTitle>
					<DialogDescription>
						{agent?.data.name} · {t('account.capabilities-description')}
					</DialogDescription>
				</DialogHeader>
				{!capabilities ? (
					<Skeleton className="h-40 w-full" />
				) : (
					<div className="space-y-5">
						<div className="grid grid-cols-3 gap-3 border-y py-3 text-center">
							<div><div className="text-lg font-semibold">{observations?.sessions ?? 0}</div><div className="text-xs text-muted-foreground">{t('account.observation-sessions')}</div></div>
							<div><div className="text-lg font-semibold">{observations?.messages ?? 0}</div><div className="text-xs text-muted-foreground">{t('account.observation-messages')}</div></div>
							<div><div className="text-lg font-semibold">{observations?.tool_failures ?? 0}</div><div className="text-xs text-muted-foreground">{t('account.observation-failures')}</div></div>
						</div>
						{capabilities.groups.map((group) => (
							<section key={group.id} className="space-y-2">
								<h3 className="text-sm font-semibold">{group.name}</h3>
								<div className="divide-y rounded-md border">
									{group.tools.map((tool) => (
										<div key={tool.name} className="grid gap-1 px-3 py-2 sm:grid-cols-[180px_1fr]">
											<div><span className="font-mono text-sm">{tool.name}</span><div className="text-xs text-muted-foreground">{tool.source}</div></div>
											<p className="text-sm text-muted-foreground">{tool.description}</p>
										</div>
									))}
								</div>
							</section>
						))}
						{capabilities.notes.map((note) => <p key={note} className="text-xs text-muted-foreground">{note}</p>)}
					</div>
				)}
			</DialogContent>
		</Dialog>
	);
}

// ─── 徽标 ────────────────────────────────────────────────────────────────────

function ModeBadge({ mode, users }: { mode: ShareMode; users: string[] }) {
	const { t } = useTranslation();
	if (mode === 'public') {
		return (
			<Badge className="gap-1 bg-emerald-50 text-emerald-700 hover:bg-emerald-50">
				<Globe className="size-3" />
				{t('share.mode-public')}
			</Badge>
		);
	}
	if (mode === 'users') {
		return (
			<Badge className="gap-1 bg-blue-50 text-blue-700 hover:bg-blue-50">
				<Users className="size-3" />
				{t('share.mode-users', { count: users.length })}
			</Badge>
		);
	}
	return (
		<Badge variant="outline" className="text-muted-foreground">
			{t('share.mode-private')}
		</Badge>
	);
}

function TypeBadge({ agent }: { agent: AgentView }) {
	const { t } = useTranslation();
	return agent.agent_type === 'leader' ? (
		<Badge variant="default" className="text-[10px]">
			{t('chat.agent.leaderBadge')}
		</Badge>
	) : (
		<Badge variant="outline" className="text-[10px] text-muted-foreground">
			{t('chat.agent.memberBadge')}
		</Badge>
	);
}

// ─── 可见性设置对话框（普通共享：发布当前活配置） ─────────────────────────────

function ShareSettingDialog({
	open,
	onOpenChange,
	agent,
	share,
	onSaved,
}: {
	open: boolean;
	onOpenChange: (open: boolean) => void;
	agent: AgentView;
	share: ShareInfo | null;
	onSaved: () => void;
}) {
	const { t } = useTranslation();
	const [mode, setMode] = useState<ShareMode>('private');
	const [users, setUsers] = useState<string[]>([]);
	const [input, setInput] = useState('');
	const [saving, setSaving] = useState(false);

	useEffect(() => {
		if (open) {
			setMode((share?.mode as ShareMode) ?? 'private');
			setUsers(share?.users ?? []);
			setInput('');
		}
	}, [open, share]);

	const addUser = () => {
		const name = input.trim();
		if (!name) return;
		if (users.includes(name)) {
			toast.warning(t('share.user-duplicated'));
			return;
		}
		if (!/^[a-zA-Z0-9_-]{2,32}$/.test(name)) {
			toast.error(t('share.user-invalid'));
			return;
		}
		setUsers([...users, name]);
		setInput('');
	};

	const save = async () => {
		setSaving(true);
		try {
			await agentShareApi.set(agent.id, mode, mode === 'users' ? users : []);
			toast.success(
				mode === 'private' ? t('share.toast-unpublished') : t('share.toast-saved'),
			);
			onOpenChange(false);
			onSaved();
		} finally {
			setSaving(false);
		}
	};

	return (
		<Dialog open={open} onOpenChange={onOpenChange}>
			<DialogContent className="sm:max-w-md">
				<DialogHeader>
					<DialogTitle>{t('share.dialog-title', { name: agent.data.name })}</DialogTitle>
					<DialogDescription>{t('share.dialog-description')}</DialogDescription>
				</DialogHeader>

				<RadioGroup value={mode} onValueChange={(v) => setMode(v as ShareMode)} className="gap-3">
					<Label
						className={cn(
							'flex cursor-pointer items-start gap-3 rounded-lg border p-3',
							mode === 'private' && 'border-primary bg-primary/5',
						)}
					>
						<RadioGroupItem value="private" className="mt-0.5" />
						<div className="space-y-1">
							<div className="text-sm font-medium">{t('share.mode-private')}</div>
							<div className="text-xs text-muted-foreground">{t('share.mode-private-desc')}</div>
						</div>
					</Label>
					<Label
						className={cn(
							'flex cursor-pointer items-start gap-3 rounded-lg border p-3',
							mode === 'users' && 'border-primary bg-primary/5',
						)}
					>
						<RadioGroupItem value="users" className="mt-0.5" />
						<div className="flex-1 space-y-1">
							<div className="text-sm font-medium">{t('share.mode-users-label')}</div>
							<div className="text-xs text-muted-foreground">{t('share.mode-users-desc')}</div>
							{mode === 'users' && (
								<div className="pt-2">
									<div className="flex gap-2">
										<Input
											value={input}
											onChange={(e) => setInput(e.target.value)}
											onKeyDown={(e) => {
												if (e.key === 'Enter') {
													e.preventDefault();
													addUser();
												}
											}}
											placeholder={t('share.user-input-placeholder')}
											className="h-8"
										/>
										<Button size="sm" variant="outline" className="h-8" onClick={addUser}>
											<UserPlus className="size-3.5" />
										</Button>
									</div>
									{users.length > 0 && (
										<div className="mt-2 flex flex-wrap gap-1.5">
											{users.map((u) => (
												<span
													key={u}
													className="inline-flex items-center gap-1 rounded-md bg-blue-50 px-2 py-0.5 text-xs text-blue-700"
												>
													{u}
													<button
														type="button"
														className="text-blue-400 hover:text-blue-700"
														onClick={() => setUsers(users.filter((x) => x !== u))}
													>
														<X className="size-3" />
													</button>
												</span>
											))}
										</div>
									)}
								</div>
							)}
						</div>
					</Label>
					<Label
						className={cn(
							'flex cursor-pointer items-start gap-3 rounded-lg border p-3',
							mode === 'public' && 'border-primary bg-primary/5',
						)}
					>
						<RadioGroupItem value="public" className="mt-0.5" />
						<div className="space-y-1">
							<div className="text-sm font-medium">{t('share.mode-public-label')}</div>
							<div className="text-xs text-muted-foreground">{t('share.mode-public-desc')}</div>
						</div>
					</Label>
				</RadioGroup>

				<DialogFooter>
					<Button variant="outline" onClick={() => onOpenChange(false)}>
						{t('common.cancel')}
					</Button>
					<Button onClick={save} disabled={saving}>
						{saving ? t('common.saving') : t('common.save')}
					</Button>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}

// ─── 复制对话框：从当前配置或版本快照分叉新个体 ──────────────────────────────

function DuplicateDialog({
	open,
	onOpenChange,
	agent,
	onDone,
}: {
	open: boolean;
	onOpenChange: (open: boolean) => void;
	agent: AgentView;
	onDone: () => void;
}) {
	const { t } = useTranslation();
	const [name, setName] = useState('');
	const [version, setVersion] = useState<string>('current');
	const [versions, setVersions] = useState<{ version: number; label: string }[]>([]);
	const [submitting, setSubmitting] = useState(false);

	useEffect(() => {
		if (!open) return;
		setName(`${agent.data.name} ${t('account.dup-suffix')}`);
		setVersion('current');
		agentVersionApi
			.list(agent.id)
			.then((s) =>
				setVersions(
					[...s.versions].reverse().map((v) => ({
						version: v.version,
						label: v.label,
					})),
				),
			)
			.catch(() => setVersions([]));
	}, [open, agent.id, agent.data.name, t]);

	const submit = async () => {
		setSubmitting(true);
		try {
			const ver = version === 'current' ? null : Number(version);
			const res = await agentVersionApi.duplicate(agent.id, name.trim(), ver);
			toast.success(t('account.dup-toast', { name: res.name }));
			onOpenChange(false);
			onDone();
		} finally {
			setSubmitting(false);
		}
	};

	return (
		<Dialog open={open} onOpenChange={onOpenChange}>
			<DialogContent className="sm:max-w-md">
				<DialogHeader>
					<DialogTitle className="flex items-center gap-2">
						<Copy className="size-4 text-primary" />
						{t('account.dup-title')}
					</DialogTitle>
					<DialogDescription>{t('account.dup-description')}</DialogDescription>
				</DialogHeader>

				<div className="flex flex-col gap-4">
					<div className="flex flex-col gap-1.5">
						<Label htmlFor="dup-name">{t('account.dup-name-label')}</Label>
						<Input
							id="dup-name"
							value={name}
							onChange={(e) => setName(e.target.value)}
							placeholder={agent.data.name}
						/>
					</div>
					<div className="flex flex-col gap-1.5">
						<Label>{t('account.dup-version-label')}</Label>
						<Select value={version} onValueChange={setVersion}>
							<SelectTrigger className="w-full">
								<SelectValue />
							</SelectTrigger>
							<SelectContent>
								<SelectItem value="current">
									{t('account.dup-current-config')}
								</SelectItem>
								{versions.map((v) => (
									<SelectItem key={v.version} value={String(v.version)}>
										{`v${v.version}${v.label ? ` · ${v.label}` : ''}`}
									</SelectItem>
								))}
							</SelectContent>
						</Select>
						<p className="text-xs text-muted-foreground">
							{t('account.dup-version-hint')}
						</p>
					</div>
				</div>

				<DialogFooter>
					<Button variant="outline" onClick={() => onOpenChange(false)}>
						{t('common.cancel')}
					</Button>
					<Button onClick={submit} disabled={submitting || !name.trim()}>
						{submitting ? t('common.saving') : t('account.dup-submit')}
					</Button>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}

// ─── 版本发布对话框：版本快照 → 独立对外产品（重命名）+ 共享 ─────────────────

export function PublishAgentDialog({
	open,
	onOpenChange,
	agent,
	onDone,
}: {
	open: boolean;
	onOpenChange: (open: boolean) => void;
	agent: AgentView;
	onDone: () => void;
}) {
	const { t } = useTranslation();
	const [versions, setVersions] = useState<VersionBrief[]>([]);
	const [version, setVersion] = useState<string>('');
	const [displayName, setDisplayName] = useState('');
	const [mode, setMode] = useState<'users' | 'public'>('users');
	const [users, setUsers] = useState<string[]>([]);
	const [input, setInput] = useState('');
	const [teamMode, setTeamMode] = useState<'blueprint' | 'auto'>('blueprint');
	const [submitting, setSubmitting] = useState(false);
	const [publication, setPublication] = useState<PublicationInfo | null>(null);

	useEffect(() => {
		if (!open) return;
		setPublication(null);
		setUsers([]);
		setInput('');
		setMode('users');
		setTeamMode('blueprint');
		agentVersionApi
			.list(agent.id)
			.then((s) => {
				const vs = [...s.versions].reverse();
				setVersions(vs);
				if (vs.length > 0) {
					const latest = String(vs[0].version);
					setVersion(latest);
					setDisplayName(`${agent.data.name} v${vs[0].version}`);
				} else {
					setVersion('');
					setDisplayName('');
				}
			})
			.catch(() => setVersions([]));
	}, [open, agent.id, agent.data.name]);

	// 所选版本的团队图纸（>0 = 快照内嵌团队定义，可选发布形态）
	const selectedBrief = versions.find((v) => String(v.version) === version);
	const hasBlueprint = (selectedBrief?.team_members ?? 0) > 0;

	const addUser = () => {
		const name = input.trim();
		if (!name) return;
		if (users.includes(name)) {
			toast.warning(t('share.user-duplicated'));
			return;
		}
		if (!/^[a-zA-Z0-9_-]{2,32}$/.test(name)) {
			toast.error(t('share.user-invalid'));
			return;
		}
		setUsers([...users, name]);
		setInput('');
	};

	const submit = async () => {
		setSubmitting(true);
		try {
			const res = await agentShareApi.publish(
				agent.id,
				Number(version),
				displayName.trim(),
				mode,
				mode === 'users' ? users : [],
				teamMode,
			);
			setPublication(res);
			toast.success(t('account.pub-toast', { name: res.display_name, url: res.mcp_url }));
			onDone();
			window.dispatchEvent(
				new CustomEvent('agentforge:publication-changed', {
					detail: { agentId: agent.id },
				}),
			);
		} finally {
			setSubmitting(false);
		}
	};

	const canSubmit =
		!!version &&
		displayName.trim().length > 0 &&
		(mode === 'public' || users.length > 0);

	const copyMcpConfig = async (publishedId: string) => {
		try {
			const { config } = await agentShareApi.createMcpConfig(publishedId);
			if (!(await copyToClipboard(JSON.stringify(config, null, 2)))) {
				throw new Error('copy failed');
			}
			toast.success(t('account.mcp-config-copied'));
		} catch {
			toast.error(t('account.mcp-copy-error'));
		}
	};

	const copyChatCurl = async (publishedId: string) => {
		try {
			const { curl } = await agentShareApi.createChatConfig(publishedId);
			if (!(await copyToClipboard(curl))) {
				throw new Error('copy failed');
			}
			toast.success(t('account.chat-curl-copied'));
		} catch {
			toast.error(t('account.mcp-copy-error'));
		}
	};

	return (
		<Dialog open={open} onOpenChange={onOpenChange}>
			<DialogContent className="sm:max-w-md">
				<DialogHeader>
					<DialogTitle className="flex items-center gap-2">
						<Rocket className="size-4 text-primary" />
						{t('account.pub-title')}
					</DialogTitle>
					<DialogDescription>{t('account.pub-description')}</DialogDescription>
				</DialogHeader>

				{publication ? (
					<>
						<div className="flex flex-col gap-3 rounded-lg border bg-muted/30 p-4">
							<div className="flex items-center gap-2 font-medium text-emerald-700">
								<Check className="size-4" />
								{t('account.pub-success')}
							</div>
							<div className="space-y-1">
								<Label>{t('account.mcp-endpoint')}</Label>
								<div className="break-all rounded-md border bg-background px-3 py-2 font-mono text-xs">
									{publication.mcp_url}
								</div>
							</div>
							<div className="space-y-1">
								<Label>{t('account.chat-endpoint')}</Label>
								<div className="break-all rounded-md border bg-background px-3 py-2 font-mono text-xs">
									{publication.chat_url}
								</div>
							</div>
							<div className="grid grid-cols-2 gap-3 text-sm">
								<div>
									<div className="text-xs text-muted-foreground">{t('account.mcp-transport')}</div>
									<div>{publication.mcp_transport}</div>
								</div>
								<div>
									<div className="text-xs text-muted-foreground">{t('account.mcp-tools')}</div>
									<div className="break-words">{publication.mcp_tools.join(', ')}</div>
								</div>
							</div>
						</div>
						<DialogFooter>
							<Button onClick={() => void copyChatCurl(publication.agent_id)}>
								<Terminal className="size-3.5" />
								{t('account.chat-curl-copy')}
							</Button>
							<Button onClick={() => void copyMcpConfig(publication.agent_id)}>
								<Copy className="size-3.5" />
								{t('account.mcp-copy-config')}
							</Button>
							<Button onClick={() => onOpenChange(false)}>{t('account.pub-finish')}</Button>
						</DialogFooter>
					</>
				) : (
					<>
						{versions.length === 0 ? (
							<div className="rounded-lg border border-dashed p-4 text-center text-sm text-muted-foreground">
								{t('account.pub-no-versions')}
							</div>
						) : (
							<div className="flex flex-col gap-4">
						<div className="flex flex-col gap-1.5">
							<Label>{t('account.pub-version-label')}</Label>
							<Select value={version} onValueChange={(v) => {
								setVersion(v);
								setDisplayName(`${agent.data.name} v${v}`);
							}}>
								<SelectTrigger className="w-full">
									<SelectValue />
								</SelectTrigger>
								<SelectContent>
									{versions.map((v) => (
										<SelectItem key={v.version} value={String(v.version)}>
											{`v${v.version}${v.label ? ` · ${v.label}` : ''}`}
										</SelectItem>
									))}
								</SelectContent>
							</Select>
						</div>
						<div className="flex flex-col gap-1.5">
							<Label htmlFor="pub-name">{t('account.pub-name-label')}</Label>
							<Input
								id="pub-name"
								value={displayName}
								onChange={(e) => setDisplayName(e.target.value)}
							/>
							<p className="text-xs text-muted-foreground">
								{t('account.pub-name-hint')}
							</p>
						</div>

						<RadioGroup value={mode} onValueChange={(v) => setMode(v as 'users' | 'public')} className="gap-3">
							<Label
								className={cn(
									'flex cursor-pointer items-start gap-3 rounded-lg border p-3',
									mode === 'users' && 'border-primary bg-primary/5',
								)}
							>
								<RadioGroupItem value="users" className="mt-0.5" />
								<div className="flex-1 space-y-1">
									<div className="text-sm font-medium">{t('share.mode-users-label')}</div>
									<div className="text-xs text-muted-foreground">{t('share.mode-users-desc')}</div>
									{mode === 'users' && (
										<div className="pt-2">
											<div className="flex gap-2">
												<Input
													value={input}
													onChange={(e) => setInput(e.target.value)}
													onKeyDown={(e) => {
														if (e.key === 'Enter') {
															e.preventDefault();
															addUser();
														}
													}}
													placeholder={t('share.user-input-placeholder')}
													className="h-8"
												/>
												<Button size="sm" variant="outline" className="h-8" onClick={addUser}>
													<UserPlus className="size-3.5" />
												</Button>
											</div>
											{users.length > 0 && (
												<div className="mt-2 flex flex-wrap gap-1.5">
													{users.map((u) => (
														<span
															key={u}
															className="inline-flex items-center gap-1 rounded-md bg-blue-50 px-2 py-0.5 text-xs text-blue-700"
														>
															{u}
															<button
																type="button"
																className="text-blue-400 hover:text-blue-700"
																onClick={() => setUsers(users.filter((x) => x !== u))}
															>
																<X className="size-3" />
															</button>
														</span>
													))}
												</div>
											)}
										</div>
									)}
								</div>
							</Label>
							<Label
							className={cn(
								'flex cursor-pointer items-start gap-3 rounded-lg border p-3',
								mode === 'public' && 'border-primary bg-primary/5',
							)}
						>
							<RadioGroupItem value="public" className="mt-0.5" />
							<div className="space-y-1">
								<div className="text-sm font-medium">{t('share.mode-public-label')}</div>
								<div className="text-xs text-muted-foreground">{t('share.mode-public-desc')}</div>
							</div>
						</Label>
					</RadioGroup>

					{hasBlueprint && (
						<div className="flex flex-col gap-1.5">
							<Label>{t('account.pub-team-mode-label')}</Label>
							<RadioGroup
								value={teamMode}
								onValueChange={(v) => setTeamMode(v as 'blueprint' | 'auto')}
								className="gap-2"
							>
								<Label
									className={cn(
										'flex cursor-pointer items-start gap-3 rounded-lg border p-3',
										teamMode === 'blueprint' && 'border-primary bg-primary/5',
									)}
								>
									<RadioGroupItem value="blueprint" className="mt-0.5" />
									<div className="space-y-1">
										<div className="text-sm font-medium">
											{t('account.pub-team-mode-blueprint-label')}
										</div>
										<div className="text-xs text-muted-foreground">
											{t('account.pub-team-mode-blueprint-desc', {
												count: selectedBrief?.team_members ?? 0,
											})}
										</div>
									</div>
								</Label>
								<Label
									className={cn(
										'flex cursor-pointer items-start gap-3 rounded-lg border p-3',
										teamMode === 'auto' && 'border-primary bg-primary/5',
									)}
								>
									<RadioGroupItem value="auto" className="mt-0.5" />
									<div className="space-y-1">
										<div className="text-sm font-medium">
											{t('account.pub-team-mode-auto-label')}
										</div>
										<div className="text-xs text-muted-foreground">
											{t('account.pub-team-mode-auto-desc')}
										</div>
									</div>
								</Label>
							</RadioGroup>
						</div>
					)}
							</div>
						)}

						<DialogFooter>
							<Button variant="outline" onClick={() => onOpenChange(false)}>
								{t('common.cancel')}
							</Button>
							<Button onClick={submit} disabled={submitting || !canSubmit}>
								{submitting ? t('common.saving') : t('account.pub-submit')}
							</Button>
						</DialogFooter>
					</>
				)}
			</DialogContent>
		</Dialog>
	);
}

// ─── 主组件：智能体管理（增删改查 + 版本 + 复制 + 发布） ─────────────────────

/**
 * 智能体管理（账户中心 Tab，2026-09-08 v2）。
 *
 * 不止"发布管理"——这是大小A 的完整增删改查入口：
 * - 新建（AgentDialog）/ 删除（DeleteDialog）
 * - 编辑（EditAgentDialog）/ 版本管理（AgentVersionDialog：历史版本/
 *   发布新版本/冻结/切换）
 * - 复制（DuplicateDialog：从当前配置或任意版本快照分叉）
 * - 发布版本（PublishAgentDialog：版本快照 → 独立对外产品，可重命名——
 *   同一智能体的 v2/v3 可分别发布给不同账号）
 * - 可见性（ShareSettingDialog：私有/指定账号/全部可见）
 * - 我的发布物（独立产品列表 + 溯源）
 * - 共享给我（只读使用）
 */
export function AgentManagement() {
	const { t } = useTranslation();
	const [agents, setAgents] = useState<AgentView[]>([]);
	const [shares, setShares] = useState<ShareInfo[]>([]);
	const [publications, setPublications] = useState<PublicationInfo[]>([]);
	const [pubUsage, setPubUsage] = useState<Map<string, PublicationUsage>>(new Map());
	const [loading, setLoading] = useState(true);

	const copyMcpConfig = async (publishedId: string) => {
		try {
			const { config } = await agentShareApi.createMcpConfig(publishedId);
			if (!(await copyToClipboard(JSON.stringify(config, null, 2)))) {
				throw new Error('copy failed');
			}
			toast.success(t('account.mcp-config-copied'));
		} catch {
			toast.error(t('account.mcp-copy-error'));
		}
	};

	const copyChatCurl = async (publishedId: string) => {
		try {
			const { curl } = await agentShareApi.createChatConfig(publishedId);
			if (!(await copyToClipboard(curl))) {
				throw new Error('copy failed');
			}
			toast.success(t('account.chat-curl-copied'));
		} catch {
			toast.error(t('account.mcp-copy-error'));
		}
	};

	// 对话框目标
	const [editing, setEditing] = useState<AgentView | null>(null);
	const [versioning, setVersioning] = useState<AgentView | null>(null);
	const [duplicating, setDuplicating] = useState<AgentView | null>(null);
	const [publishing, setPublishing] = useState<AgentView | null>(null);
	const [settingShare, setSettingShare] = useState<AgentView | null>(null);
	const [deleting, setDeleting] = useState<AgentView | null>(null);
	const [viewingCapabilities, setViewingCapabilities] = useState<AgentView | null>(null);

	const load = useCallback(async () => {
		setLoading(true);
		try {
			const [agentRes, shareRes, pubRes, usageRes] = await Promise.all([
				agentApi.list(),
				agentShareApi.mine(),
				agentShareApi.publications().catch(() => ({ publications: [] as PublicationInfo[] })),
				// 发布者视角：跨用户聚合大A及团队消耗（迭代决策输入）
				agentShareApi
					.publicationsUsage()
					.catch(() => ({ publications: [] as PublicationUsage[] })),
			]);
			setAgents(agentRes.agents);
			setShares(shareRes.shares);
			setPublications(pubRes.publications);
			setPubUsage(
				new Map(usageRes.publications.map((p) => [p.agent_id, p])),
			);
		} finally {
			setLoading(false);
		}
	}, []);

	useEffect(() => {
		void load();
	}, [load]);

	const me = getUserId();
	const shareByAgent = useMemo(
		() => new Map(shares.map((s) => [s.agent_id, s])),
		[shares],
	);
	const publishedIds = useMemo(
		() => new Set(publications.map((p) => p.agent_id)),
		[publications],
	);
	const myAgents = useMemo(
		() => agents.filter((a) => a.editable),
		[agents],
	);
	const sharedToMe = useMemo(
		() => agents.filter((a) => !a.editable && a.user_id !== me),
		[agents, me],
	);

	const handleDelete = async () => {
		if (!deleting) return;
		const target = deleting;
		// 发布物：先下架（清共享 + 溯源）再删本体
		if (publishedIds.has(target.id)) {
			await agentShareApi.remove(target.id).catch(() => undefined);
		}
		await agentApi.delete(target.id);
		setDeleting(null);
		await load();
	};

	if (loading) {
		return (
			<div className="flex flex-col gap-4">
				<Skeleton className="h-10 w-64" />
				<Skeleton className="h-48 rounded-xl" />
				<Skeleton className="h-32 rounded-xl" />
			</div>
		);
	}

	return (
		<div className="flex flex-col gap-6">
			<CapabilitiesDialog agent={viewingCapabilities} onClose={() => setViewingCapabilities(null)} />
			{/* 我的智能体：完整增删改查 */}
			<Card className="gap-3">
				<CardHeader className="flex-row items-center justify-between space-y-0">
					<div className="space-y-0.5">
						<CardTitle className="flex items-center gap-2 text-base">
							<Share2 className="size-4 text-primary" />
							{t('share.my-agents')}
						</CardTitle>
						<CardDescription>{t('account.manage-description')}</CardDescription>
					</div>
					<AgentDialog onCreated={() => void load()}>
						<Button size="sm">
							<Plus className="size-3.5" />
							{t('account.new-agent')}
						</Button>
					</AgentDialog>
				</CardHeader>
				<CardContent>
					{myAgents.length === 0 ? (
						<Empty className="border-none">
							<EmptyHeader>
								<EmptyTitle>{t('share.no-agents-title')}</EmptyTitle>
								<EmptyDescription>{t('share.no-agents-description')}</EmptyDescription>
							</EmptyHeader>
						</Empty>
					) : (
						<Table>
							<TableHeader>
								<TableRow>
									<TableHead>{t('common.name')}</TableHead>
									<TableHead>{t('share.type')}</TableHead>
									<TableHead>{t('account.col-version')}</TableHead>
									<TableHead>{t('share.visibility')}</TableHead>
									<TableHead className="text-right">{t('account.col-actions')}</TableHead>
								</TableRow>
							</TableHeader>
							<TableBody>
								{myAgents.map((a) => {
									const s = shareByAgent.get(a.id) ?? null;
									const mode = (s?.mode as ShareMode) ?? 'private';
									const isPub = publishedIds.has(a.id);
									return (
										<TableRow key={a.id}>
											<TableCell className="max-w-[240px]">
												<div className="flex items-center gap-2">
													<span className="truncate font-medium">{a.data.name}</span>
													{isPub && (
														<Badge className="shrink-0 gap-1 bg-violet-50 text-violet-700 hover:bg-violet-50">
															<Rocket className="size-3" />
															{t('account.pub-badge')}
														</Badge>
													)}
												</div>
											</TableCell>
											<TableCell>
												<TypeBadge agent={a} />
											</TableCell>
											<TableCell>
												{a.version?.current_version != null ? (
													<Badge variant="outline" className="font-mono text-xs">
														v{a.version.current_version}
													</Badge>
												) : (
													<span className="text-xs text-muted-foreground">—</span>
												)}
											</TableCell>
											<TableCell>
												<ModeBadge mode={mode} users={s?.users ?? []} />
											</TableCell>
											<TableCell className="text-right">
												<DropdownMenu>
													<DropdownMenuTrigger asChild>
														<Button variant="ghost" size="icon-sm">
															<Ellipsis />
														</Button>
													</DropdownMenuTrigger>
													<DropdownMenuContent align="end" className="w-auto">
													<DropdownMenuItem onClick={() => setViewingCapabilities(a)}>
														<Wrench />
														{t('account.act-capabilities')}
													</DropdownMenuItem>
														<DropdownMenuItem onClick={() => setEditing(a)}>
															<Pencil />
															{t('account.act-edit')}
														</DropdownMenuItem>
														<DropdownMenuItem onClick={() => setVersioning(a)}>
															<History />
															{t('account.act-versions')}
														</DropdownMenuItem>
														<DropdownMenuItem onClick={() => setDuplicating(a)}>
															<Copy />
															{t('account.act-duplicate')}
														</DropdownMenuItem>
														<DropdownMenuItem onClick={() => setPublishing(a)}>
															<Rocket />
															{t('account.act-publish')}
														</DropdownMenuItem>
														<DropdownMenuItem onClick={() => setSettingShare(a)}>
															<Share2 />
															{mode === 'private'
																? t('share.publish')
																: t('share.edit-visibility')}
														</DropdownMenuItem>
														<DropdownMenuSeparator />
														<DropdownMenuItem
															variant="destructive"
															onClick={() => setDeleting(a)}
														>
															<Trash2 />
															{t('account.act-delete')}
														</DropdownMenuItem>
													</DropdownMenuContent>
												</DropdownMenu>
											</TableCell>
										</TableRow>
									);
								})}
							</TableBody>
						</Table>
					)}
				</CardContent>
			</Card>

			{/* 我的发布物：版本快照发布的独立对外产品 */}
			<Card className="gap-3">
				<CardHeader>
					<CardTitle className="flex items-center gap-2 text-base">
						<Rocket className="size-4 text-violet-600" />
						{t('account.pubs-title')}
						{publications.length > 0 && (
							<Badge variant="secondary">{publications.length}</Badge>
						)}
					</CardTitle>
					<CardDescription>{t('account.pubs-description')}</CardDescription>
				</CardHeader>
				<CardContent>
					{publications.length === 0 ? (
						<Empty className="border-none">
							<EmptyHeader>
								<EmptyTitle>{t('account.pubs-empty-title')}</EmptyTitle>
								<EmptyDescription>{t('account.pubs-empty-description')}</EmptyDescription>
							</EmptyHeader>
						</Empty>
					) : (
						<div className="flex flex-col gap-2">
							{publications.map((p) => {
								const u = pubUsage.get(p.agent_id);
								return (
								<div
									key={p.agent_id}
									className="flex items-center gap-3 rounded-lg border px-3 py-2"
								>
									<Rocket className="size-4 shrink-0 text-violet-600" />
									<div className="min-w-0 flex-1">
										<div className="flex items-center gap-2">
											<span className="truncate text-sm font-medium">
												{p.display_name}
											</span>
											<ModeBadge mode={p.mode as ShareMode} users={p.users} />
											<Badge
												variant="outline"
												className={p.team_mode === 'auto'
													? 'gap-1 border-amber-200 bg-amber-50 px-1.5 py-0 text-[10px] text-amber-700'
													: 'gap-1 border-emerald-200 bg-emerald-50 px-1.5 py-0 text-[10px] text-emerald-700'}
											>
												{p.team_mode === 'auto'
													? t('account.pub-team-auto-badge')
													: t('account.pub-team-blueprint-badge')}
											</Badge>
										</div>
										<div className="text-xs text-muted-foreground">
											{t('account.pub-source', {
												name: p.source_agent_name || p.source_agent_id.slice(0, 8),
												version: p.source_version,
											})}
										</div>
									</div>
									{/* 使用统计（发布者视角：迭代决策的数据回顾） */}
									{u && u.totals.calls > 0 && (
										<div
											className="flex shrink-0 items-center gap-2 text-xs text-muted-foreground"
											title={t('account.pub-usage-tooltip', {
												users: u.active_users,
												tokens: formatNumber(u.totals.in + u.totals.out),
											})}
										>
											<span className="inline-flex items-center gap-1">
												<Activity className="size-3.5 text-primary" />
												{t('account.pub-usage-line', {
													users: u.active_users,
													calls: u.totals.calls,
													tokens: formatNumber(u.totals.in + u.totals.out),
												})}
											</span>
										</div>
									)}
									<Button
										size="sm"
										variant="outline"
										title={t('account.chat-curl-title')}
										onClick={() => void copyChatCurl(p.agent_id)}
									>
										<Terminal className="size-3.5" />
										{t('account.chat-curl-copy')}
									</Button>
									<Button
										size="sm"
										variant="outline"
										title={t('account.mcp-copy-title')}
										onClick={() => void copyMcpConfig(p.agent_id)}
									>
										<Copy className="size-3.5" />
										{t('account.mcp-copy-config')}
									</Button>
									<Button
										size="sm"
										variant="ghost"
										title={t('share.edit-visibility')}
										onClick={() => {
											const target = agents.find((x) => x.id === p.agent_id);
											if (target) setSettingShare(target);
										}}
									>
										<Settings2 className="size-3.5" />
									</Button>
								</div>
								);
							})}
						</div>
					)}
				</CardContent>
			</Card>

			{/* 共享给我：他人发布、我可使用（只读） */}
			<Card className="gap-3">
				<CardHeader>
					<CardTitle className="flex items-center gap-2 text-base">
						<Users className="size-4 text-primary" />
						{t('share.shared-to-me')}
						{sharedToMe.length > 0 && (
							<Badge variant="secondary">{sharedToMe.length}</Badge>
						)}
					</CardTitle>
					<CardDescription>{t('share.shared-to-me-description')}</CardDescription>
				</CardHeader>
				<CardContent>
					{sharedToMe.length === 0 ? (
						<Empty className="border-none">
							<EmptyHeader>
								<EmptyTitle>{t('share.no-shared-title')}</EmptyTitle>
								<EmptyDescription>{t('share.no-shared-description')}</EmptyDescription>
							</EmptyHeader>
						</Empty>
					) : (
						<div className="flex flex-col gap-2">
							{sharedToMe.map((a) => (
								<div
									key={a.id}
									className="flex items-center gap-3 rounded-lg border px-3 py-2"
								>
									<Check className="size-4 shrink-0 text-emerald-600" />
									<div className="min-w-0 flex-1">
										<div className="flex items-center gap-2">
											<span className="truncate text-sm font-medium">
												{a.data.name}
											</span>
											<TypeBadge agent={a} />
										</div>
										<div className="text-xs text-muted-foreground">
											{t('share.owner-label', { owner: a.user_id })}
										</div>
									</div>
									<Badge variant="outline" className="text-muted-foreground">
										{t('common.readOnly')}
									</Badge>
								</div>
							))}
						</div>
					)}
				</CardContent>
			</Card>

			{/* 对话框组 */}
			{editing && (
				<EditAgentDialog
					open
					onOpenChange={(open) => !open && setEditing(null)}
					agent={editing}
					onUpdated={() => void load()}
				/>
			)}
			{versioning && (
				<AgentVersionDialog
					open
					onOpenChange={(open) => !open && setVersioning(null)}
					agent={versioning}
					onUpdated={() => void load()}
				/>
			)}
			{duplicating && (
				<DuplicateDialog
					open
					onOpenChange={(open) => !open && setDuplicating(null)}
					agent={duplicating}
					onDone={() => void load()}
				/>
			)}
			{publishing && (
				<PublishAgentDialog
					open
					onOpenChange={(open) => !open && setPublishing(null)}
					agent={publishing}
					onDone={() => void load()}
				/>
			)}
			{settingShare && (
				<ShareSettingDialog
					open
					onOpenChange={(open) => !open && setSettingShare(null)}
					agent={settingShare}
					share={shareByAgent.get(settingShare.id) ?? null}
					onSaved={() => void load()}
				/>
			)}
			{deleting && (
				<DeleteDialog
					open
					onOpenChange={(open) => !open && setDeleting(null)}
					title={t('common.deleteTitle', {
						entity: t('dialog-agent-delete.entity'),
						name: deleting.data.name,
					})}
					description={t('common.deleteDescription')}
					confirmLabel={t('dialog-agent-delete.confirm')}
					onConfirm={handleDelete}
				/>
			)}
		</div>
	);
}
