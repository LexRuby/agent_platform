import { Copy, KeyRound, RefreshCw, Terminal, Unplug } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { toast } from 'sonner';

import { agentShareApi, apiKeyApi, type AccountApiKey } from '@/api';
import { agentVersionApi } from '@/api/agentVersion';
import { ApiError } from '@/api/client';
import type { ChatPublicationConfig } from '@/api/types';
import { PanelEmpty } from '@/components/panel/PanelEmpty';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import {
	Select,
	SelectContent,
	SelectItem,
	SelectTrigger,
	SelectValue,
} from '@/components/ui/select';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useTranslation } from '@/i18n/useI18n';
import { copyToClipboard } from '@/utils/common';

type Language = 'curl' | 'python' | 'node';
type LoadState = 'loading' | 'ready' | 'unpublished' | 'error';

function buildExamples(config: ChatPublicationConfig): Record<Language, string> {
	const endpoint = JSON.stringify(config.endpoint);
	const token = JSON.stringify(config.token);
	return {
		curl: config.curl,
		python: `import json
from urllib.request import Request, urlopen

endpoint = ${endpoint}
token = ${token}
payload = json.dumps({"task": "你好，请介绍一下你自己"}).encode("utf-8")
request = Request(
    endpoint,
    data=payload,
    headers={
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
        "Idempotency-Key": "request-001",
    },
    method="POST",
)

with urlopen(request) as response:
    for raw_line in response:
        line = raw_line.decode("utf-8").strip()
        if not line.startswith("data: "):
            continue
        event = json.loads(line[6:])
        event_type = event.get("type")
        if event_type == "META":
            print("session_id:", event["session_id"])
        elif event_type == "TEXT_BLOCK_DELTA":
            print(event.get("delta", ""), end="", flush=True)
        elif event_type == "SUMMARY":
            print("\\n\\nSUMMARY:", json.dumps(event, ensure_ascii=False))`,
		node: `const endpoint = ${endpoint};
const token = ${token};

const response = await fetch(endpoint, {
  method: "POST",
  headers: {
    Authorization: "Bearer " + token,
    "Content-Type": "application/json",
    "Idempotency-Key": "request-001",
  },
  body: JSON.stringify({ task: "你好，请介绍一下你自己" }),
});
if (!response.ok) throw new Error(await response.text());
if (!response.body) throw new Error("Missing response stream");

const handleFrame = (frame) => {
  const line = frame.split(/\\r?\\n/).find((item) => item.startsWith("data: "));
  if (!line) return;
  const event = JSON.parse(line.slice(6));
  if (event.type === "META") console.error("session_id:", event.session_id);
  if (event.type === "TEXT_BLOCK_DELTA") process.stdout.write(event.delta || "");
  if (event.type === "SUMMARY") console.log("\\n\\nSUMMARY:", JSON.stringify(event));
};

const reader = response.body.getReader();
const decoder = new TextDecoder();
let buffer = "";
while (true) {
  const { done, value } = await reader.read();
  if (done) break;
  buffer += decoder.decode(value, { stream: true });
  const frames = buffer.split(/\\r?\\n\\r?\\n/);
  buffer = frames.pop() || "";
  for (const frame of frames) handleFrame(frame);
}
buffer += decoder.decode();
if (buffer.trim()) handleFrame(buffer);`,
	};
}

function withApiToken(config: ChatPublicationConfig, token: string): ChatPublicationConfig {
	return {
		...config,
		token,
		auth: `Bearer ${token}`,
		issued: true,
		curl: config.curl.replace(
			/Bearer (?:<API_TOKEN>|af_mcp_[A-Za-z0-9_-]+)/,
			`Bearer ${token}`,
		),
	};
}

interface LoadedChatConfig {
	publishedId: string;
	publishedVersion: number | null;
	config: ChatPublicationConfig;
}

async function loadChatConfig(agentId: string): Promise<LoadedChatConfig | null> {
	try {
		const config = await agentShareApi.getChatConfig(agentId);
		return { publishedId: agentId, publishedVersion: null, config };
	} catch (error) {
		if (!(error instanceof ApiError && error.status === 404)) throw error;
	}

	const [versionStatus, { publications }] = await Promise.all([
		agentVersionApi.list(agentId),
		agentShareApi.publications(),
	]);
	const currentVersion = versionStatus.current_version;
	if (currentVersion == null) return null;
	const publication = publications
		.filter(
			(item) => item.source_agent_id === agentId && item.source_version === currentVersion,
		)
		.sort((left, right) => right.published_at.localeCompare(left.published_at))[0];
	if (!publication) return null;
	const config = await agentShareApi.getChatConfig(publication.agent_id);
	return { publishedId: publication.agent_id, publishedVersion: currentVersion, config };
}

interface InvocationPanelProps {
	agentId: string | null;
}

export function InvocationPanel({ agentId }: InvocationPanelProps) {
	const { t } = useTranslation();
	const [config, setConfig] = useState<ChatPublicationConfig | null>(null);
	const [publishedId, setPublishedId] = useState<string | null>(null);
	const [publishedVersion, setPublishedVersion] = useState<number | null>(null);
	const [loadState, setLoadState] = useState<LoadState>('loading');
	const [language, setLanguage] = useState<Language>('curl');
	const [issuing, setIssuing] = useState(false);
	const [reloadKey, setReloadKey] = useState(0);
	const [keysReloadKey, setKeysReloadKey] = useState(0);
	const [apiKeys, setApiKeys] = useState<AccountApiKey[]>([]);
	const [selectedKeyId, setSelectedKeyId] = useState('');

	useEffect(() => {
		let cancelled = false;
		setConfig(null);
		setPublishedId(null);
		setPublishedVersion(null);
		if (!agentId) {
			setLoadState('unpublished');
			return;
		}
		setLoadState('loading');
		loadChatConfig(agentId)
			.then((result) => {
				if (cancelled) return;
				if (!result) {
					setLoadState('unpublished');
					return;
				}
				setPublishedId(result.publishedId);
				setPublishedVersion(result.publishedVersion);
				setConfig(result.config);
				setLoadState('ready');
			})
			.catch((error: unknown) => {
				if (cancelled) return;
				setLoadState(
					error instanceof ApiError && error.status === 404 ? 'unpublished' : 'error',
				);
			});
		return () => {
			cancelled = true;
		};
	}, [agentId, reloadKey]);

	useEffect(() => {
		const handlePublicationChanged = (event: Event) => {
			const detail = (event as CustomEvent<{ agentId?: string }>).detail;
			if (detail?.agentId === agentId) setReloadKey((value) => value + 1);
		};
		window.addEventListener('agentforge:publication-changed', handlePublicationChanged);
		window.addEventListener('agentforge:version-changed', handlePublicationChanged);
		const handleApiKeysChanged = () => setKeysReloadKey((value) => value + 1);
		window.addEventListener('agentforge:api-keys-changed', handleApiKeysChanged);
		return () => {
			window.removeEventListener('agentforge:publication-changed', handlePublicationChanged);
			window.removeEventListener('agentforge:version-changed', handlePublicationChanged);
			window.removeEventListener('agentforge:api-keys-changed', handleApiKeysChanged);
		};
	}, [agentId]);

	useEffect(() => {
		let cancelled = false;
		setApiKeys([]);
		setSelectedKeyId('');
		if (!publishedId) return;
		apiKeyApi
			.list()
			.then(async ({ keys }) => {
				if (cancelled) return;
				setApiKeys(keys);
				const keyId = keys[0]?.id ?? '';
				setSelectedKeyId(keyId);
				if (!keyId) return;
				const secret = await apiKeyApi.reveal(keyId);
				if (!cancelled) {
					setConfig((current) => (current ? withApiToken(current, secret.token) : current));
				}
			})
			.catch(() => undefined);
		return () => {
			cancelled = true;
		};
	}, [publishedId, keysReloadKey]);

	const examples = useMemo(() => (config ? buildExamples(config) : null), [config]);

	const issueCredential = async () => {
		if (!publishedId) return;
		setIssuing(true);
		try {
			const result = await apiKeyApi.create();
			setApiKeys((current) => [result, ...current]);
			setSelectedKeyId(result.id);
			setConfig((current) => (current ? withApiToken(current, result.token) : current));
			window.dispatchEvent(new Event('agentforge:api-keys-changed'));
			toast.success(t('panel.invocation.credentialIssued'));
		} catch {
			// The API client displays the server error.
		} finally {
			setIssuing(false);
		}
	};

	const selectApiKey = async (keyId: string) => {
		setSelectedKeyId(keyId);
		try {
			const secret = await apiKeyApi.reveal(keyId);
			setConfig((current) => (current ? withApiToken(current, secret.token) : current));
		} catch {
			// The API client displays the server error.
		}
	};

	const copyExample = async () => {
		if (!examples) return;
		const copied = await copyToClipboard(examples[language]);
		if (copied) toast.success(t('panel.invocation.copied'));
		else toast.error(t('panel.invocation.copyError'));
	};

	if (!agentId) {
		return <PanelEmpty icon={Terminal} title={t('panel.invocation.selectAgent')} />;
	}
	if (loadState === 'loading') {
		return <div className="p-3 text-xs text-muted-foreground">{t('panel.loading')}</div>;
	}
	if (loadState === 'unpublished') {
		return (
			<PanelEmpty
				icon={Unplug}
				title={t('panel.invocation.unpublishedTitle')}
				description={t('panel.invocation.unpublishedDescription')}
			/>
		);
	}
	if (loadState === 'error' || !config || !examples) {
		return (
			<div className="flex flex-col items-center gap-2">
				<PanelEmpty
					icon={Terminal}
					title={t('panel.invocation.loadError')}
					description={t('panel.invocation.loadErrorDescription')}
				/>
				<Button variant="outline" size="sm" onClick={() => setReloadKey((value) => value + 1)}>
					<RefreshCw className="size-3.5" />
					{t('common.retry')}
				</Button>
			</div>
		);
	}

	return (
		<div className="flex flex-col gap-3 px-1 pb-2">
			<p className="text-xs text-muted-foreground">{t('panel.invocation.description')}</p>
			<div className="rounded-md border bg-muted/30 px-2.5 py-2">
				<div className="mb-1 flex items-center justify-between text-[10px] font-medium uppercase text-muted-foreground">
					<span>POST</span>
					{publishedVersion != null && <Badge variant="outline">v{publishedVersion}</Badge>}
				</div>
				<code className="break-all text-[11px]">{config.endpoint}</code>
				{config.model && (
					<div className="mt-2 border-t pt-2 text-[11px] text-muted-foreground">
						<div>{t('panel.invocation.fixedModel')}: <code className="break-all text-foreground">{config.model}</code></div>
						<div className="mt-1">{config.credential_policy}</div>
					</div>
				)}
			</div>
			<div className="flex flex-col gap-1.5">
				{apiKeys.length > 0 && (
					<div className="flex flex-col gap-1.5">
						<Label>{t('panel.invocation.selectCredential')}</Label>
						<Select value={selectedKeyId} onValueChange={(value) => void selectApiKey(value)}>
							<SelectTrigger className="w-full">
								<SelectValue />
							</SelectTrigger>
							<SelectContent>
								{apiKeys.map((key) => (
									<SelectItem key={key.id} value={key.id}>
										{`${key.name} · ${key.id.slice(0, 12)}…`}
									</SelectItem>
								))}
							</SelectContent>
						</Select>
					</div>
				)}
				<Button size="sm" variant="outline" disabled={issuing} onClick={() => void issueCredential()}>
					<KeyRound className="size-3.5" />
					{t('panel.invocation.issueCredential')}
				</Button>
				<p className="text-[11px] leading-4 text-muted-foreground">
					{config.issued
						? t('panel.invocation.credentialReady')
						: t('panel.invocation.credentialWarning')}
				</p>
			</div>
			<Tabs value={language} onValueChange={(value) => setLanguage(value as Language)}>
				<TabsList className="grid w-full grid-cols-3">
					<TabsTrigger value="curl">cURL</TabsTrigger>
					<TabsTrigger value="python">Python</TabsTrigger>
					<TabsTrigger value="node">Node.js</TabsTrigger>
				</TabsList>
			</Tabs>
			<div className="relative min-w-0">
				<Button
					variant="secondary"
					size="icon-xs"
					className="absolute right-1.5 top-1.5 z-10"
					title={t('panel.invocation.copy')}
					onClick={() => void copyExample()}
				>
					<Copy className="size-3" />
				</Button>
				<pre className="max-h-96 overflow-auto rounded-md border bg-muted/40 p-3 pr-9 text-[11px] leading-5">
					<code>{examples[language]}</code>
				</pre>
			</div>
			{language === 'node' && (
				<p className="text-[11px] text-muted-foreground">{t('panel.invocation.nodeRequirement')}</p>
			)}
			<div className="rounded-md border border-dashed px-2.5 py-2 text-[11px] leading-4 text-muted-foreground">
				{t('panel.invocation.streamHint')}
			</div>
		</div>
	);
}
