import { Copy, KeyRound, Plus, Trash2 } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';

import { apiKeyApi } from '@/api';
import type { AccountApiKey, CreatedAccountApiKey } from '@/api';
import { DeleteDialog } from '@/components/dialog/DeleteDialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty';
import { Skeleton } from '@/components/ui/skeleton';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { useTranslation } from '@/i18n/useI18n';
import { copyToClipboard } from '@/utils/common';

export function ApiKeyManagement() {
	const { t } = useTranslation();
	const [keys, setKeys] = useState<AccountApiKey[]>([]);
	const [created, setCreated] = useState<CreatedAccountApiKey | null>(null);
	const [revoking, setRevoking] = useState<AccountApiKey | null>(null);
	const [loading, setLoading] = useState(true);
	const [creating, setCreating] = useState(false);

	const load = useCallback(async () => {
		setLoading(true);
		try {
			const result = await apiKeyApi.list();
			setKeys(result.keys);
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
			const result = await apiKeyApi.create();
			setCreated(result);
			setKeys((current) => [result, ...current]);
			window.dispatchEvent(new Event('agentforge:api-keys-changed'));
			toast.success(t('account.api-key-created'));
		} finally {
			setCreating(false);
		}
	};

	const copyKey = async (keyId: string) => {
		const result = await apiKeyApi.reveal(keyId);
		if (await copyToClipboard(result.token)) toast.success(t('account.api-key-copied'));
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
					<div>
						<Button disabled={creating} onClick={() => void createKey()}>
							<Plus className="size-4" />
							{t('account.api-key-create')}
						</Button>
					</div>
					{created && (
						<div className="flex flex-col gap-2 rounded-md border bg-muted/30 p-3">
							<div className="text-sm font-medium">{t('account.api-key-created-once')}</div>
							<div className="flex items-center gap-2">
								<code className="min-w-0 flex-1 break-all rounded bg-background px-2 py-1.5 text-xs">
									{created.token}
								</code>
								<Button variant="outline" size="icon-sm" onClick={() => void copyKey(created.id)}>
									<Copy className="size-3.5" />
								</Button>
							</div>
						</div>
					)}
				</CardContent>
			</Card>

			<Card>
				<CardHeader>
					<CardTitle className="text-base">{t('account.api-key-list')}</CardTitle>
				</CardHeader>
				<CardContent>
					{loading ? (
						<Skeleton className="h-32 w-full" />
					) : keys.length === 0 ? (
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
									<TableHead>{t('account.api-key-scope')}</TableHead>
									<TableHead>Key ID</TableHead>
									<TableHead>{t('account.api-key-created-at')}</TableHead>
									<TableHead className="text-right">{t('account.actions')}</TableHead>
								</TableRow>
							</TableHeader>
							<TableBody>
								{keys.map((key) => (
									<TableRow key={key.id}>
										<TableCell>
											<Badge variant="outline">{t('account.api-key-scope-account')}</Badge>
										</TableCell>
										<TableCell className="font-mono text-xs">{key.id.slice(0, 12)}…</TableCell>
										<TableCell>{new Date(key.created_at).toLocaleString()}</TableCell>
										<TableCell>
											<div className="flex justify-end gap-1">
												<Button variant="ghost" size="icon-sm" title={t('account.api-key-copy')} onClick={() => void copyKey(key.id)}>
													<Copy className="size-3.5" />
												</Button>
												<Button variant="ghost" size="icon-sm" title={t('account.api-key-revoke')} onClick={() => setRevoking(key)}>
													<Trash2 className="size-3.5 text-destructive" />
												</Button>
											</div>
										</TableCell>
									</TableRow>
								))}
							</TableBody>
						</Table>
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
					window.dispatchEvent(new Event('agentforge:api-keys-changed'));
				}}
			/>
		</div>
	);
}
