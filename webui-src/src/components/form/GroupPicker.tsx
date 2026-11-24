import { Plus } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { agentGroupApi } from '@/api';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
	Select,
	SelectContent,
	SelectItem,
	SelectTrigger,
	SelectValue,
} from '@/components/ui/select';

const UNGROUPED = '__ungrouped__';
const NEW_GROUP = '__new_group__';

interface Props {
	/** 当前选中的分组名；null 表示未分组。 */
	value: string | null;
	onChange: (group: string | null) => void;
}

/**
 * 创建/编辑小A 时选择分组：可沿用已有分组、归入「未分组」，
 * 或内联新建一个空分组（建好即选中）。
 */
export function GroupPicker({ value, onChange }: Props) {
	const { t } = useTranslation();
	const [groups, setGroups] = useState<string[]>([]);
	const [creating, setCreating] = useState(false);
	const [draft, setDraft] = useState('');

	useEffect(() => {
		agentGroupApi
			.list()
			.then((s) => setGroups(s.groups))
			.catch(() => setGroups([]));
	}, []);

	const handleChange = (v: string) => {
		if (v === NEW_GROUP) {
			setCreating(true);
			return;
		}
		if (v === UNGROUPED) {
			onChange(null);
			return;
		}
		onChange(v);
	};

	const confirmCreate = async () => {
		const name = draft.trim();
		if (!name) return;
		try {
			const s = await agentGroupApi.create(name);
			setGroups(s.groups);
			onChange(name);
		} catch {
			// 错误已由 client 弹 toast
		} finally {
			setCreating(false);
			setDraft('');
		}
	};

	const selectValue = value ?? UNGROUPED;

	return (
		<div className="space-y-1.5">
			<span className="text-sm font-medium">{t('chat.agent.groupLabel')}</span>
			{creating ? (
				<div className="flex items-center gap-1.5">
					<Input
						autoFocus
						value={draft}
						onChange={(e) => setDraft(e.target.value)}
						onKeyDown={(e) => {
							if (e.key === 'Enter') {
								e.preventDefault();
								confirmCreate();
							}
							if (e.key === 'Escape') {
								setCreating(false);
								setDraft('');
							}
						}}
						placeholder={t('chat.agent.newGroupPlaceholder')}
					/>
					<Button
						type="button"
						size="sm"
						onClick={confirmCreate}
						disabled={!draft.trim()}
					>
						{t('common.create')}
					</Button>
					<Button
						type="button"
						size="sm"
						variant="ghost"
						onClick={() => {
							setCreating(false);
							setDraft('');
						}}
					>
						{t('common.cancel')}
					</Button>
				</div>
			) : (
				<Select value={selectValue} onValueChange={handleChange}>
					<SelectTrigger className="w-full">
						<SelectValue />
					</SelectTrigger>
					<SelectContent>
						<SelectItem value={UNGROUPED}>{t('chat.agent.ungrouped')}</SelectItem>
						{groups.map((g) => (
							<SelectItem key={g} value={g}>
								{g}
							</SelectItem>
						))}
						<SelectItem value={NEW_GROUP}>
							<Plus className="size-3" />
							{t('chat.agent.newGroup')}
						</SelectItem>
					</SelectContent>
				</Select>
			)}
		</div>
	);
}
