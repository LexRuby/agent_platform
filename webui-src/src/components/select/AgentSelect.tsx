import {
	ArrowDown,
	ArrowUp,
	Bot,
	Check,
	ChevronDown,
	ChevronRight,
	Crown,
	Lock,
	MoreHorizontal,
	Plus,
	Trash2,
} from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';

import type { AgentView } from '@/api';
import { agentGroupApi } from '@/api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
	DropdownMenu,
	DropdownMenuContent,
	DropdownMenuGroup,
	DropdownMenuLabel,
	DropdownMenuSeparator,
	DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Input } from '@/components/ui/input';
import { useTranslation } from '@/i18n/useI18n.ts';
import { cn } from '@/lib/utils';

interface Props extends Omit<React.ComponentPropsWithoutRef<typeof Button>, 'onChange' | 'value'> {
	agents: AgentView[];
	/** Currently selected agent id, or `null` when none is selected. */
	value?: string | null;
	onChange?: (agentId: string) => void;
	/** Override the trigger label shown when no agent is selected. */
	placeholder?: string;
	className?: string;
}

/** 未分组伪分组的 key（真实分组名不与它冲突即可）。 */
const UNGROUPED_KEY = '__ungrouped__';

function readRecentAgentIds(): string[] {
	try {
		const value = JSON.parse(localStorage.getItem('agentforge-agent-recent') || '[]');
		return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : [];
	} catch {
		return [];
	}
}

interface GroupState {
	groups: string[];
	members: Record<string, string[]>;
}

/**
 * Agent picker used in the chat sidebar. Rendered on top of the
 * shadcn dropdown-menu primitives (same base as `LlmSelect`).
 *
 * 分组规则（动态分组系统，前端部分）：
 * - 分组结构（组间顺序 + 组内成员 + 空分组）来自后端 ``GET /agent-groups``，
 *   分组名显示顺序即组间顺序；未出现在任何分组的 agent 归入「未分组」排在最后。
 * - 组内顺序按「最近互动」排列（recent first），未分组的也在最末；
 *   跨组移动 / 组间排序通过拖拽或分组操作菜单完成。
 * - 分组可折叠；支持内联新建空分组 / 重命名 / 删除 / 上移 / 下移。
 */
export function AgentSelect({ agents, value, onChange, placeholder, className, ...props }: Props) {
	const { t } = useTranslation();
	const [open, setOpen] = useState(false);
	const selected = agents.find((a) => a.id === value) ?? null;
	const selectedId = selected?.id;
	const selectedType: 'leader' | 'member' = selected?.agent_type === 'leader' ? 'leader' : 'member';
	const [activeType, setActiveType] = useState<'leader' | 'member'>(
		selectedType,
	);
	const [recentAgentIds, setRecentAgentIds] = useState<string[]>(readRecentAgentIds);
	const [groupState, setGroupState] = useState<GroupState>({ groups: [], members: {} });
	const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
	const [creating, setCreating] = useState(false);
	const [newGroupName, setNewGroupName] = useState('');
	const [actionsFor, setActionsFor] = useState<string | null>(null);
	const [renameDraft, setRenameDraft] = useState('');
	const [dragging, setDragging] = useState<
		{ type: 'agent'; id: string } | { type: 'group'; name: string } | null
	>(null);

	useEffect(() => {
		if (selectedId) setActiveType(selectedType);
	}, [selectedId, selectedType]);

	// 打开下拉时刷新分组结构（空分组 / 组间顺序 / 最近创建均实时反映）
	const loadGroups = async () => {
		try {
			setGroupState(await agentGroupApi.list());
		} catch {
			// 拉取失败保留旧结构，不打断选择
		}
	};
	useEffect(() => {
		if (open) void loadGroups();
	}, [open]);

	const sortedAgents = useMemo(() => {
		const rank = new Map(recentAgentIds.map((id, index) => [id, index]));
		return [...agents].sort((a, b) => {
			const recentA = rank.get(a.id);
			const recentB = rank.get(b.id);
			if (recentA !== undefined || recentB !== undefined) {
				return (recentA ?? Number.MAX_SAFE_INTEGER) - (recentB ?? Number.MAX_SAFE_INTEGER);
			}
			return String(b.updated_at || b.created_at).localeCompare(String(a.updated_at || a.created_at));
		});
	}, [agents, recentAgentIds]);

	const displayLabel = selected
		? selected.data.name
		: (placeholder ?? t('chat.agent.selectPlaceholder'));

	const leaders = sortedAgents.filter((a) => a.agent_type === 'leader');
	const members = sortedAgents.filter((a) => a.agent_type !== 'leader');
	const visibleAgents = activeType === 'leader' ? leaders : members;
	const visibleYours = visibleAgents.filter((a) => a.editable);
	const visibleShared = visibleAgents.filter((a) => !a.editable);

	const markRecent = (agent: AgentView) => {
		const next = [agent.id, ...recentAgentIds.filter((id) => id !== agent.id)].slice(0, 100);
		setRecentAgentIds(next);
		try {
			localStorage.setItem('agentforge-agent-recent', JSON.stringify(next));
		} catch {
			// Selection must still work when browser storage is unavailable.
		}
	};

	const select = (agent: AgentView) => {
		markRecent(agent);
		onChange?.(agent.id);
		setOpen(false);
	};

	const typeBadge = (agent: AgentView) =>
		agent.agent_type === 'leader' ? (
			<Badge
				variant="default"
				className="text-[10px] px-1 py-0 shrink-0"
				title={t('chat.agent.leaderTooltip')}
			>
				{t('chat.agent.leaderBadge')}
			</Badge>
		) : (
			<Badge
				variant="outline"
				className="text-[10px] px-1 py-0 shrink-0 text-muted-foreground"
				title={t('chat.agent.memberTooltip')}
			>
				{t('chat.agent.memberBadge')}
			</Badge>
		);

	// ── 分组成员映射（以后端 groupState 为单一事实源） ──
	const memberIdSets = useMemo(() => {
		const map = new Map<string, Set<string>>();
		for (const g of groupState.groups) map.set(g, new Set(groupState.members[g] ?? []));
		return map;
	}, [groupState]);

	const groupedIds = useMemo(() => {
		const s = new Set<string>();
		for (const ids of Object.values(groupState.members)) for (const id of ids) s.add(id);
		return s;
	}, [groupState]);

	const membersOf = (list: AgentView[], g: string) => {
		const ids = memberIdSets.get(g);
		if (!ids) return [];
		return list.filter((a) => ids.has(a.id));
	};
	const ungroupedOf = (list: AgentView[]) => list.filter((a) => !groupedIds.has(a.id));

	// ── 分组操作 ──
	const applyGroups = (s: GroupState) => setGroupState(s);

	const moveAgent = async (agentId: string, group: string | null) => {
		setDragging(null);
		try {
			applyGroups(await agentGroupApi.assign(agentId, group));
		} catch {
			// 错误已由 client 弹 toast
		}
	};

	const createGroup = async () => {
		const name = newGroupName.trim();
		if (!name) return;
		try {
			applyGroups(await agentGroupApi.create(name));
			setNewGroupName('');
			setCreating(false);
		} catch {
			// 错误已 toast
		}
	};

	const renameGroup = async (oldName: string) => {
		const n = renameDraft.trim();
		setActionsFor(null);
		setRenameDraft('');
		if (!n || n === oldName) return;
		try {
			applyGroups(await agentGroupApi.rename(oldName, n));
		} catch {
			// 错误已 toast
		}
	};

	const deleteGroup = async (name: string) => {
		setActionsFor(null);
		if (!window.confirm(t('chat.agent.deleteGroupConfirm'))) return;
		try {
			applyGroups(await agentGroupApi.remove(name));
		} catch {
			// 错误已 toast
		}
	};

	const reorderGroup = async (name: string, dir: -1 | 1) => {
		const groups = [...groupState.groups];
		const idx = groups.indexOf(name);
		if (idx < 0) return;
		const target = idx + dir;
		if (target < 0 || target >= groups.length) return;
		[groups[idx], groups[target]] = [groups[target], groups[idx]];
		try {
			applyGroups(await agentGroupApi.setOrder(groups));
		} catch {
			// 错误已 toast
		}
	};

	const reorderGroupByDrop = async (dragName: string, targetName: string) => {
		setDragging(null);
		const groups = [...groupState.groups];
		const from = groups.indexOf(dragName);
		const to = groups.indexOf(targetName);
		if (from < 0 || to < 0 || from === to) return;
		groups.splice(from, 1);
		groups.splice(to, 0, dragName);
		try {
			applyGroups(await agentGroupApi.setOrder(groups));
		} catch {
			// 错误已 toast
		}
	};

	// ── 拖拽 ──
	const onAgentDragStart = (e: React.DragEvent, agent: AgentView) => {
		e.dataTransfer.effectAllowed = 'move';
		setDragging({ type: 'agent', id: agent.id });
	};
	const onGroupDragStart = (e: React.DragEvent, name: string) => {
		e.dataTransfer.effectAllowed = 'move';
		setDragging({ type: 'group', name });
	};
	const onGroupDragOver = (e: React.DragEvent) => {
		if (dragging) e.preventDefault();
	};
	const onGroupDrop = (e: React.DragEvent, key: string) => {
		e.preventDefault();
		if (!dragging) return;
		if (dragging.type === 'agent') {
			void moveAgent(dragging.id, key === UNGROUPED_KEY ? null : key);
		} else if (dragging.type === 'group' && key !== UNGROUPED_KEY) {
			void reorderGroupByDrop(dragging.name, key);
		}
	};
	const clearDragging = () => setDragging(null);

	const toggleCollapse = (key: string) => {
		setCollapsed((prev) => {
			const next = new Set(prev);
			if (next.has(key)) next.delete(key);
			else next.add(key);
			return next;
		});
	};

	// ── 渲染 ──
	const renderItem = (agent: AgentView) => {
		const isSelected = agent.id === value;
		return (
			<div
				key={agent.id}
				draggable={agent.editable}
				onDragStart={agent.editable ? (e) => onAgentDragStart(e, agent) : undefined}
				onDragEnd={clearDragging}
				className="group/item flex items-center gap-1 rounded-md px-1 py-0.5 hover:bg-accent/50"
			>
				<button
					type="button"
					onClick={() => select(agent)}
					className="flex min-w-0 flex-1 items-start gap-1.5 py-1 text-left"
				>
					<Check
						className={`size-3.5 shrink-0 ${isSelected ? 'opacity-100' : 'opacity-0'}`}
					/>
					<span className="min-w-0 flex-1 whitespace-normal break-words leading-5" title={agent.data.name}>{agent.data.name}</span>
					{typeBadge(agent)}
					{agent.version?.frozen && (
						<Badge
							variant="secondary"
							className="shrink-0 gap-0.5 px-1 py-0 text-[10px]"
							title={t('chat.agent.frozenTooltip', {
								version: agent.version.current_version ?? '-',
							})}
						>
							<Lock className="size-2.5" />
							v{agent.version.current_version ?? '-'}
						</Badge>
					)}
					{!agent.editable && (
						<Badge
							variant="secondary"
							className="text-[10px] px-1 py-0"
							title={t('common.readOnlyTooltip')}
						>
							{t('common.readOnly')}
						</Badge>
					)}
				</button>
			</div>
		);
	};

	const renderGroupHeader = (name: string, count: number, isUngrouped: boolean) => {
		const key = isUngrouped ? UNGROUPED_KEY : name;
		const isCollapsed = collapsed.has(key);
		const label = isUngrouped ? t('chat.agent.ungrouped') : name;
		const isEmpty = !isUngrouped && count === 0;
		return (
			<div
				className={cn(
					'mt-1 flex items-center gap-1 rounded-md px-1 py-1 first:mt-0 hover:bg-accent/40',
					dragging && 'ring-1 ring-primary/40',
				)}
				draggable={!isUngrouped}
				onDragStart={!isUngrouped ? (e) => onGroupDragStart(e, name) : undefined}
				onDragEnd={clearDragging}
				onDragOver={onGroupDragOver}
				onDrop={(e) => onGroupDrop(e, key)}
			>
				<button
					type="button"
					onClick={() => toggleCollapse(key)}
					className="flex min-w-0 flex-1 items-center gap-1 text-left"
				>
					<ChevronRight
						className={cn('size-3 shrink-0 transition-transform', !isCollapsed && 'rotate-90')}
					/>
					<span className="text-[11px] font-medium uppercase tracking-wider opacity-70">{label}</span>
					<span className="text-[10px] opacity-45">{count}</span>
					{isEmpty && <span className="text-[10px] opacity-35">({t('chat.agent.emptyGroup')})</span>}
				</button>
				{!isUngrouped && (
					<button
						type="button"
						onClick={() => {
							setActionsFor(actionsFor === name ? null : name);
							setRenameDraft(name);
						}}
						className="size-5 shrink-0 rounded text-muted-foreground opacity-0 transition-opacity hover:bg-accent group-hover/gh:opacity-100"
						title={t('chat.agent.renameGroup')}
					>
						<MoreHorizontal className="size-3.5" />
					</button>
				)}
			</div>
		);
	};

	const renderGroupActions = (name: string) => (
		<div className="mb-1 flex flex-col gap-1 rounded-md bg-accent/20 px-1.5 py-1.5">
			<div className="flex items-center gap-1">
				<Input
					autoFocus
					value={renameDraft}
					onChange={(e) => setRenameDraft(e.target.value)}
					onKeyDown={(e) => {
						if (e.key === 'Enter') {
							e.preventDefault();
							void renameGroup(name);
						}
						if (e.key === 'Escape') {
							setActionsFor(null);
							setRenameDraft('');
						}
					}}
					className="h-7 text-xs"
				/>
				<Button type="button" size="sm" className="h-7" onClick={() => void renameGroup(name)}>
					{t('common.save')}
				</Button>
			</div>
			<div className="flex items-center gap-1">
				<Button
					type="button"
					variant="outline"
					size="sm"
					className="h-7 flex-1 gap-1"
					onClick={() => void reorderGroup(name, -1)}
					title={t('chat.agent.moveUp')}
				>
					<ArrowUp className="size-3.5" />
					{t('chat.agent.moveUp')}
				</Button>
				<Button
					type="button"
					variant="outline"
					size="sm"
					className="h-7 flex-1 gap-1"
					onClick={() => void reorderGroup(name, 1)}
					title={t('chat.agent.moveDown')}
				>
					<ArrowDown className="size-3.5" />
					{t('chat.agent.moveDown')}
				</Button>
				<Button
					type="button"
					variant="destructive"
					size="sm"
					className="h-7"
					onClick={() => void deleteGroup(name)}
					title={t('chat.agent.deleteGroup')}
				>
					<Trash2 className="size-3.5" />
				</Button>
			</div>
		</div>
	);

	const renderEditableGroups = (list: AgentView[]) => (
		<>
			{groupState.groups.map((g) => {
				const items = membersOf(list, g);
				const isCollapsed = collapsed.has(g);
				return (
					<div key={g}>
						{renderGroupHeader(g, items.length, false)}
						{!isCollapsed && items.map(renderItem)}
						{actionsFor === g && renderGroupActions(g)}
					</div>
				);
			})}
			{(() => {
				const ungrouped = ungroupedOf(list);
				const isCollapsed = collapsed.has(UNGROUPED_KEY);
				return (
					<div>
						{renderGroupHeader(UNGROUPED_KEY, ungrouped.length, true)}
						{!isCollapsed && ungrouped.map(renderItem)}
					</div>
				);
			})()}
			{creating ? (
				<div className="mt-1 flex items-center gap-1 px-1">
					<Input
						autoFocus
						value={newGroupName}
						onChange={(e) => setNewGroupName(e.target.value)}
						onKeyDown={(e) => {
							if (e.key === 'Enter') {
								e.preventDefault();
								void createGroup();
							}
							if (e.key === 'Escape') {
								setCreating(false);
								setNewGroupName('');
							}
						}}
						placeholder={t('chat.agent.newGroupPlaceholder')}
						className="h-7 text-xs"
					/>
					<Button type="button" size="sm" className="h-7" onClick={() => void createGroup()} disabled={!newGroupName.trim()}>
						{t('common.create')}
					</Button>
					<Button type="button" size="sm" variant="ghost" className="h-7" onClick={() => { setCreating(false); setNewGroupName(''); }}>
						{t('common.cancel')}
					</Button>
				</div>
			) : (
				<button
					type="button"
					onClick={() => setCreating(true)}
					className="mt-1 flex w-full items-center gap-1.5 rounded-md px-2 py-1.5 text-xs text-muted-foreground hover:bg-accent/50"
				>
					<Plus className="size-3.5" />
					{t('chat.agent.newGroup')}
				</button>
			)}
		</>
	);

	return (
		<DropdownMenu open={open} onOpenChange={setOpen}>
			<DropdownMenuTrigger asChild>
				<Button
					variant="outline"
					size="sm"
					className={cn('justify-between gap-1 font-normal', className)}
					{...props}
				>
					<span className="min-w-0 whitespace-normal break-words text-left leading-5">{displayLabel}</span>
					<ChevronDown className="size-3.5 text-muted-foreground" />
				</Button>
			</DropdownMenuTrigger>
			<DropdownMenuContent align="start" className="w-[min(30rem,calc(100vw-1rem))] max-h-[min(32rem,calc(100vh-5rem))] overflow-y-auto p-1">
				{agents.length === 0 ? (
					<div className="px-2 py-3 text-center text-sm text-muted-foreground">
						<p className="font-medium">{t('chat.agent.emptyTitle')}</p>
						<p className="text-xs mt-1">{t('chat.agent.emptyDescription')}</p>
					</div>
				) : (
					<>
						<div className="grid grid-cols-2 gap-1 p-1" role="tablist" aria-label={t('chat.agent.typeLabel')}>
							<button type="button" role="tab" aria-selected={activeType === 'leader'} onClick={() => setActiveType('leader')} className={cn('flex items-center justify-center gap-2 rounded-md px-3 py-2 text-sm font-medium', activeType === 'leader' ? 'bg-accent text-accent-foreground' : 'text-muted-foreground hover:bg-accent/60')}>
								<Crown className="size-4" />{t('chat.agent.groupLeader')}<span className="text-xs opacity-60">{leaders.length}</span>
							</button>
							<button type="button" role="tab" aria-selected={activeType === 'member'} onClick={() => setActiveType('member')} className={cn('flex items-center justify-center gap-2 rounded-md px-3 py-2 text-sm font-medium', activeType === 'member' ? 'bg-accent text-accent-foreground' : 'text-muted-foreground hover:bg-accent/60')}>
								<Bot className="size-4" />{t('chat.agent.groupMember')}<span className="text-xs opacity-60">{members.length}</span>
							</button>
						</div>
						<DropdownMenuSeparator />
						{visibleAgents.length === 0 ? (
							<div className="px-2 py-6 text-center text-sm text-muted-foreground">{t('chat.agent.emptyType')}</div>
						) : (
							<>
								{visibleYours.length > 0 && <DropdownMenuGroup>
									<DropdownMenuLabel>{t('chat.agent.groupYours')}</DropdownMenuLabel>
									{renderEditableGroups(visibleYours)}
								</DropdownMenuGroup>}
								{visibleYours.length > 0 && visibleShared.length > 0 && <DropdownMenuSeparator />}
								{visibleShared.length > 0 && <DropdownMenuGroup>
									<DropdownMenuLabel>{t('chat.agent.groupShared')}</DropdownMenuLabel>
									{visibleShared.map(renderItem)}
								</DropdownMenuGroup>}
							</>
						)}
					</>
				)}
			</DropdownMenuContent>
		</DropdownMenu>
	);
}
