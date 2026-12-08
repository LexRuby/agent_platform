import { BookText, ChevronDown, Copy, Search, SearchX, Wrench } from 'lucide-react';
import { useMemo, useState } from 'react';
import { toast } from 'sonner';

import type { AgentSkill } from '@/api';
import { Markdown } from '@/components/markdown';
import { PanelEmpty } from '@/components/panel/PanelEmpty';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { InputGroup, InputGroupAddon, InputGroupInput } from '@/components/ui/input-group';
import { copyToClipboard } from '@/utils/common';

interface AgentSkillsPanelProps {
    /** 该 agent 的显示名（用于头部提示）。 */
    agentName: string;
    /** 已注册技能 + 内置能力（由 useAgentSkills 拉取）。 */
    skills: AgentSkill[];
    /** 是否仍在加载。 */
    loading?: boolean;
}

/**
 * Agent「技能」tab 的只读浏览面板：按类别分组展示该 agent 已注册的
 * 专利技能包与内置能力，可展开阅读技能正文（markdown）。只读，无编辑。
 */
export function AgentSkillsPanel({ agentName, skills, loading = false }: AgentSkillsPanelProps) {
    const [search, setSearch] = useState('');
    const [expanded, setExpanded] = useState<Set<string>>(new Set());

    const q = search.trim().toLowerCase();
    const filtered = useMemo(() => {
        if (!q) return skills;
        return skills.filter(
            (s) =>
                s.name.toLowerCase().includes(q) ||
                s.description.toLowerCase().includes(q) ||
                s.tags.some((tag) => tag.toLowerCase().includes(q)),
        );
    }, [skills, q]);

    // 按 category 分组，保留后端返回顺序（注册技能在前，内置能力在后）。
    const groups = useMemo(() => {
        const map = new Map<string, AgentSkill[]>();
        for (const skill of filtered) {
            const list = map.get(skill.category) ?? [];
            list.push(skill);
            map.set(skill.category, list);
        }
        return Array.from(map.entries());
    }, [filtered]);

    const toggle = (id: string) => {
        setExpanded((prev) => {
            const next = new Set(prev);
            if (next.has(id)) next.delete(id);
            else next.add(id);
            return next;
        });
    };

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-y-2">
            <div className="flex items-center justify-between">
                <span className="text-sm text-muted-foreground">
                    {agentName ? `已注册技能 · ${agentName}` : '已注册技能'}
                </span>
                <Badge variant="outline" className="px-1.5 text-[10px]">
                    {skills.length}
                </Badge>
            </div>

            <InputGroup>
                <InputGroupInput
                    placeholder="搜索技能 / 描述 / 标签"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                />
                <InputGroupAddon align="inline-end">
                    <Search />
                </InputGroupAddon>
            </InputGroup>

            {loading ? (
                <div className="flex flex-1 items-center justify-center">
                    <p className="text-sm text-muted-foreground">加载中…</p>
                </div>
            ) : filtered.length === 0 ? (
                <PanelEmpty
                    icon={q ? SearchX : BookText}
                    title={q ? '未找到匹配技能' : '暂无注册技能'}
                    description={
                        q
                            ? `没有与「${search}」匹配的技能`
                            : '该智能体尚未注册任何技能'
                    }
                />
            ) : (
                <div className="flex min-h-0 flex-1 flex-col gap-y-3 overflow-y-auto scroll-fade pb-1">
                    {groups.map(([category, items]) => (
                        <div key={category} className="flex flex-col gap-y-1.5">
                            <div className="flex items-baseline gap-x-1.5 px-0.5">
                                <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                                    {category}
                                </span>
                                <span className="text-[10px] text-muted-foreground/70">
                                    {items.length}
                                </span>
                            </div>
                            {items.map((skill) => (
                                <SkillCard
                                    key={skill.id}
                                    skill={skill}
                                    expanded={expanded.has(skill.id)}
                                    onToggle={() => toggle(skill.id)}
                                />
                            ))}
                        </div>
                    ))}
                </div>
            )}
        </div>
    );
}

function SkillCard({
    skill,
    expanded,
    onToggle,
}: {
    skill: AgentSkill;
    expanded: boolean;
    onToggle: () => void;
}) {
    const isRegistered = skill.source === 'registered';
    const expandable = Boolean(skill.markdown);
    const usageExample = `请使用「${skill.name}」处理当前工作区中的材料，并按技能要求交付结果。如果缺少必要输入，请先告诉我需要补充什么。`;
    const copyUsage = async () => {
        if (await copyToClipboard(usageExample)) toast.success('使用示例已复制，粘贴到对话框即可');
        else toast.error('复制失败，请展开技能后手动查看用法');
    };

    return (
        <div className="rounded-lg border bg-card/60 px-2.5 py-2">
            <button
                type="button"
                className="flex w-full items-start gap-x-2 text-left"
                onClick={expandable ? onToggle : undefined}
            >
                <span className="mt-0.5 grid size-6 shrink-0 place-items-center rounded-md bg-muted text-muted-foreground">
                    {isRegistered ? <BookText className="size-3.5" /> : <Wrench className="size-3.5" />}
                </span>
                <span className="flex min-w-0 flex-1 flex-col gap-y-0.5">
                    <span className="flex items-center gap-x-1.5">
                        <span className="truncate text-sm font-medium">{skill.name}</span>
                        <Badge variant={isRegistered ? 'secondary' : 'outline'} className="px-1 text-[10px]">
                            {isRegistered ? '注册' : '内置'}
                        </Badge>
                    </span>
                    <span className="line-clamp-2 text-xs text-muted-foreground">
                        {skill.description}
                    </span>
                    {skill.tags.length > 0 && (
                        <span className="mt-1 flex flex-wrap gap-x-1 gap-y-1">
                            {skill.tags.map((tag) => (
                                <Badge
                                    key={tag}
                                    variant="ghost"
                                    className="px-1 text-[10px] text-muted-foreground"
                                >
                                    {tag}
                                </Badge>
                            ))}
                        </span>
                    )}
                </span>
                {expandable && (
                    <ChevronDown
                        className={`mt-1 size-4 shrink-0 text-muted-foreground transition-transform ${
                            expanded ? 'rotate-180' : ''
                        }`}
                    />
                )}
            </button>
            <div className="mt-1.5 flex justify-end border-t pt-1.5">
                <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    className="h-6 gap-1 px-1.5 text-[11px] text-muted-foreground"
                    title={usageExample}
                    onClick={() => void copyUsage()}
                >
                    <Copy className="size-3" />
                    复制使用示例
                </Button>
            </div>
            {skill.markdown && expanded && (
                <div className="mt-2 border-t pt-2">
                    <Markdown className="text-xs">{skill.markdown}</Markdown>
                </div>
            )}
        </div>
    );
}
