import { Copy, History, KeyRound, Plus, Trash2 } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';

import { apiKeyApi } from '@/api';
import type { AccountApiKey, ApiKeyAuditEvent, CreatedAccountApiKey } from '@/api';
import { DeleteDialog } from '@/components/dialog/DeleteDialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Textarea } from '@/components/ui/textarea';
import { useTranslation } from '@/i18n/useI18n';
import { copyToClipboard } from '@/utils/common';

export function ApiKeyManagement() {
	const { t } = useTranslation();
	const [keys, setKeys] = useState<AccountApiKey[]>([]);
	const [events, setEvents] = useState<ApiKeyAuditEvent[]>([]);
	const [created, setCreated] = useState<CreatedAccountApiKey | null>(null);
	const [revoking, setRevoking] = useState<AccountApiKey | null>(null);
	const [loading, setLoading] = useState(true);
	const [creating, setCreating] = useState(false);
	const [name, setName] = useState('');
	const [description, setDescription] = useState('');
	const [expiry, setExpiry] = useState('never');

	const load = useCallback(async () => {
		setLoading(true);
		try {
			const [result, audit] = await Promise.all([apiKeyApi.list(), apiKeyApi.audit()]);
			setKeys(result.keys);
			setEvents(audit.events);
		} finally {
			setLoading(false);
		}
	}, []);

	useEffect(() => {
		void load();
	}, [load]);

	const createKey = async () => {
		setCreating(true);
		try {
			const result = await apiKeyApi.create({
				name: name.trim() || t('account.api-key-default-name'),
				description: description.trim(),
				expires_in_days: expiry === 'never' ? null : Number(expiry),
			});
			setCreated(result);
			setKeys((current) => [result, ...current]);
			setName('');
			setDescription('');
			setEvents((await apiKeyApi.audit()).events);
			window.dispatchEvent(new Event('agentforge:api-keys-changed'));
			toast.success(t('account.api-key-created'));
		} finally {
			setCreating(false);
		}
	};

	const copyKey = async (keyId: string) => {
		const result = await apiKeyApi.reveal(keyId);
		if (await copyToClipboard(result.token)) toast.success(t('account.api-key-copied'));
		setEvents((await apiKeyApi.audit()).events);
	};

	return (
		<div className="flex flex-col gap-5">
			<Card>
				<CardHeader>
					<CardTitle className="flex items-center gap-2 text-base">
						<KeyRound className="size-4" />
						{t('account.api-key-title')}
					</CardTitle>
					<CardDescription>{t('account.api-key-description')}</CardDescription>
				</CardHeader>
				<CardContent className="flex flex-col gap-4">
					<div className="grid gap-3 lg:grid-cols-[1fr_1fr_180px_auto] lg:items-end">
						<div className="flex flex-col gap-1.5">
							<Label htmlFor="api-key-name">{t('common.name')}</Label>
							<Input id="api-key-name" value={name} maxLength={50} placeholder={t('account.api-key-name-placeholder')} onChange={(event) => setName(event.target.value)} />
						</div>
						<div className="flex flex-col gap-1.5">
							<Label htmlFor="api-key-description">{t('account.api-key-purpose')}</Label>
							<Textarea id="api-key-description" value={description} maxLength={200} rows={1} placeholder={t('account.api-key-purpose-placeholder')} onChange={(event) => setDescription(event.target.value)} />
						</div>
						<div className="flex flex-col gap-1.5">
							<Label>{t('account.api-key-expiry')}</Label>
							<Select value={expiry} onValueChange={setExpiry}>
								<SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
								<SelectContent>
									<SelectItem value="never">{t('account.api-key-never-expires')}</SelectItem>
									<SelectItem value="30">{t('account.api-key-days', { days: 30 })}</SelectItem>
									<SelectItem value="90">{t('account.api-key-days', { days: 90 })}</SelectItem>
									<SelectItem value="365">{t('account.api-key-days', { days: 365 })}</SelectItem>
								</SelectContent>
							</Select>
						</div>
						<Button disabled={creating} onClick={() => void createKey()}>
							<Plus className="size-4" />
							{t('account.api-key-create')}
						</Button>
					</div>
					{created && (
						<div className="flex flex-col gap-2 rounded-md border bg-muted/30 p-3">
							<div className="text-sm font-medium">{t('account.api-key-created-once')}</div>
							<div className="flex items-center gap-2">
								<code className="min-w-0 flex-1 break-all rounded bg-background px-2 py-1.5 text-xs">{created.token}</code>
								<Button variant="outline" size="icon-sm" onClick={() => void copyKey(created.id)}><Copy className="size-3.5" /></Button>
							</div>
						</div>
					)}
				</CardContent>
			</Card>

			<Card>
				<CardHeader><CardTitle className="text-base">{t('account.api-key-list')}</CardTitle></CardHeader>
				<CardContent>
					{loading ? <Skeleton className="h-32 w-full" /> : keys.length === 0 ? (
						<Empty className="border-none py-8">
							<EmptyHeader>
								<EmptyTitle>{t('account.api-key-empty')}</EmptyTitle>
								<EmptyDescription>{t('account.api-key-empty-description')}</EmptyDescription>
							</EmptyHeader>
						</Empty>
					) : (
						<Table>
							<TableHeader>
								<TableRow>
									<TableHead>{t('common.name')}</TableHead>
									<TableHead>Key ID</TableHead>
									<TableHead>{t('account.api-key-expiry')}</TableHead>
									<TableHead>{t('account.api-key-last-used')}</TableHead>
									<TableHead className="text-right">{t('account.actions')}</TableHead>
								</TableRow>
							</TableHeader>
							<TableBody>
								{keys.map((key) => (
									<TableRow key={key.id}>
										<TableCell>
											<div className="font-medium">{key.name}</div>
											{key.description && <div className="max-w-[240px] truncate text-xs text-muted-foreground" title={key.description}>{key.description}</div>}
											<Badge variant="outline" className="mt-1">{key.status === 'active' ? t('account.api-key-scope-account') : t('account.api-key-expired')}</Badge>
										</TableCell>
										<TableCell className="font-mono text-xs">{key.id.slice(0, 12)}…</TableCell>
										<TableCell className="text-xs">{key.expires_at ? new Date(key.expires_at).toLocaleString() : t('account.api-key-never-expires')}</TableCell>
										<TableCell className="text-xs">
											<div>{key.last_used_at ? new Date(key.last_used_at).toLocaleString() : '—'}</div>
											<div className="text-muted-foreground">{t('account.api-key-use-count', { count: key.use_count })}</div>
										</TableCell>
										<TableCell>
											<div className="flex justify-end gap-1">
												<Button variant="ghost" size="icon-sm" title={t('account.api-key-copy')} onClick={() => void copyKey(key.id)}><Copy className="size-3.5" /></Button>
												<Button variant="ghost" size="icon-sm" title={t('account.api-key-revoke')} onClick={() => setRevoking(key)}><Trash2 className="size-3.5 text-destructive" /></Button>
											</div>
										</TableCell>
									</TableRow>
								))}
							</TableBody>
						</Table>
					)}
				</CardContent>
			</Card>

			<Card>
				<CardHeader>
					<CardTitle className="flex items-center gap-2 text-base"><History className="size-4" />{t('account.api-key-audit')}</CardTitle>
					<CardDescription>{t('account.api-key-audit-description')}</CardDescription>
				</CardHeader>
				<CardContent>
					{events.length === 0 ? <div className="text-sm text-muted-foreground">{t('common.noData')}</div> : (
						<div className="flex flex-col gap-2">
							{events.slice(0, 20).map((event, index) => (
								<div key={`${event.created_at}:${event.key_id}:${index}`} className="flex items-center justify-between gap-3 border-b pb-2 text-xs last:border-none">
									<Badge variant="outline">{t(`account.api-key-event-${event.action}`)}</Badge>
									<code className="text-muted-foreground">{event.key_id.slice(0, 12)}…</code>
									<span className="ml-auto text-muted-foreground">{new Date(event.created_at).toLocaleString()}</span>
								</div>
							))}
						</div>
					)}
				</CardContent>
			</Card>
			<DeleteDialog
				open={revoking !== null}
				onOpenChange={(open) => !open && setRevoking(null)}
				title={t('account.api-key-revoke-title')}
				description={t('account.api-key-revoke-description')}
				confirmLabel={t('account.api-key-revoke')}
				onConfirm={async () => {
					if (!revoking) return;
					await apiKeyApi.revoke(revoking.id);
					setKeys((current) => current.filter((item) => item.id !== revoking.id));
					setRevoking(null);
					setEvents((await apiKeyApi.audit()).events);
					window.dispatchEvent(new Event('agentforge:api-keys-changed'));
				}}
			/>
		</div>
	);
}
