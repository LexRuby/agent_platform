import { EventType } from '@agentscope-ai/agentscope/event';
import type {
	AgentEvent,
	CustomEvent,
	DataBlockStartEvent,
	DataBlockDeltaEvent,
	DataBlockEndEvent,
	ReplyStartEvent,
	ToolResultEndEvent,
	UserConfirmResultEvent,
} from '@agentscope-ai/agentscope/event';
import { appendEvent, AssistantMsg, UserMsg } from '@agentscope-ai/agentscope/message';
import type { Msg, ContentBlock } from '@agentscope-ai/agentscope/message';
import type { ToolCallBlock, ToolResultBlock } from '@agentscope-ai/agentscope/message';
import { useState, useCallback, useRef, useEffect } from 'react';

import { sessionApi, takeFreshlyCreated } from '@/api';
import { chatApi } from '@/api';
import { ApiError } from '@/api/client';
import { useAudioManager } from '@/context/AudioContext';
import { splitPatentExtractionContent } from '@/utils/patentBatch';
import { uuid } from '@/utils/uuid';

/**
 * One pending subagent HITL request, projected from a team *member*
 * session onto its *leader* session so the leader UI can render and
 * resolve it. Mirrors the Python payload written by
 * ``SubagentHitlProjector`` and pushed/replayed as a ``CustomEvent``
 * (``name="subagent_require_user_confirm"``).
 */
export type SubagentHitlEntry = {
	worker_session_id: string;
	worker_agent_id: string;
	worker_agent_name: string;
	reply_id: string;
	event_type: 'require_user_confirm' | 'require_external_execution';
	/** The original ``RequireUserConfirmEvent`` payload (serialized). */
	event: { tool_calls?: ToolCallBlock[] } & Record<string, unknown>;
	created_at: string;
};

/**
 * Return true if ``msg`` is an assistant reply currently parked on a
 * pending tool_call (awaiting user confirmation or an external
 * execution result). Used both to detect the "in-flight reply on page
 * load" case and as the SDK-gap workaround that hides the confirm
 * card once the paired tool_result lands.
 */
const hasPendingToolCall = (msg: Msg | undefined): boolean => {
	if (!msg || msg.role !== 'assistant') return false;
	for (const block of msg.content) {
		if (block.type !== 'tool_call') continue;
		const state = (block as ToolCallBlock).state;
		if (state === 'asking' || state === 'submitted') return true;
	}
	return false;
};

const hitlKey = (e: { worker_session_id: string; reply_id: string }) =>
	`${e.worker_session_id}:${e.reply_id}`;

/**
 * Lifecycle phase of the reply currently owned by this session.
 *
 * - ``idle`` — no in-flight reply; the send button is enabled.
 * - ``streaming`` — a reply is in progress (either actively producing
 *   events or parked awaiting HITL). The send button is replaced by a
 *   Stop button. The parked-vs-generating distinction is not tracked
 *   here; HITL cards render themselves from message content when a
 *   ``RequireUserConfirmEvent`` block is present.
 * - ``interrupting`` — the user has requested a stop and we are
 *   waiting for the backend's terminating ``ReplyEndEvent``. Stop
 *   button is shown but disabled so users cannot spam it. Falls back
 *   to ``idle`` after a 10s safety timeout in case the terminating
 *   event never arrives (dropped SSE frame, backend bug, etc.).
 */
export type ReplyPhase = 'idle' | 'streaming' | 'interrupting';

/** Safety fallback: force phase back to idle if REPLY_END is not seen. */
const INTERRUPT_TIMEOUT_MS = 10_000;

/**
 * Manages messages for a single ``(agentId, sessionId)`` pair.
 *
 * Event delivery has two independent channels:
 *
 * - **History** — ``GET /sessions/{sid}/messages`` fetches persisted
 *   ``Msg`` objects (each a complete reply).
 * - **Live stream** — ``GET /sessions/{sid}/stream`` is a long-lived
 *   SSE connection that pushes ``AgentEvent`` deltas as they are
 *   produced by any chat run on this session (user-triggered,
 *   background retrigger, team member message, …).
 *
 * The hook opens the SSE connection immediately after fetching
 * history. User input and human-in-the-loop confirmations are sent
 * via ``POST /chat/`` (fire-and-forget); the resulting events arrive
 * through the already-open SSE connection.
 *
 * ``phase`` moves to ``streaming`` as soon as a user submission starts,
 * then follows ``ReplyStartEvent`` / ``ReplyEndEvent``. The synchronous
 * submission guard closes the HTTP/SSE gap where a double click could
 * otherwise start two runs. Calling ``interrupt()`` moves it to
 * ``interrupting`` until the terminating ``ReplyEndEvent`` arrives (or
 * a 10s safety timeout fires).
 *
 * @param agentId - The agent whose session to subscribe. ``null`` to
 *   skip.
 * @param sessionId - The session to subscribe. ``null`` to skip.
 * @returns Object with ``msgs``, ``loading``, ``phase``, ``error``,
 *   ``send``, ``onUserConfirm``, and ``abort``. ``loading`` stays true
 *   until the history for the *current* ``(agentId, sessionId)`` has
 *   landed, so ``msgs`` must not be rendered while it is set.
 */
export function useMessages(
	agentId: string | null,
	sessionId: string | null,
	options?: {
		/** Enable bounded, sequential batching for the patent extraction agent. */
		batchPatentExtraction?: boolean;
		/**
		 * Called when a ``CUSTOM`` event with ``name="team_updated"``
		 * arrives — the team membership has changed (TeamCreate /
		 * AgentCreate / TeamDelete ran). The typical response is to
		 * refetch the session list so the team sidebar updates.
		 */
		onTeamUpdated?: () => void;
		/**
		 * Called when a ``CUSTOM`` event with ``name="state_updated"``
		 * arrives — agent state (tasks / permission) changed during a
		 * tool call. The ``value`` payload contains the latest
		 * ``tasks_context`` and ``permission_context``.
		 */
		onStateUpdated?: (value: Record<string, unknown>) => void;
		/** Called after file-capable tools finish and when a reply ends. */
		onArtifactActivity?: () => void;
	},
) {
	const [msgs, setMsgs] = useState<Msg[]>([]);
	// The (agent, session) pair `msgs` actually belongs to. Loading is
	// derived from it rather than set inside the fetch effect: an effect
	// runs *after* the render that changed `sessionId`, so a flag it owns
	// is still `false` for one frame — long enough to paint the empty
	// state over a session that does have messages.
	const [loadedKey, setLoadedKey] = useState<string | null>(null);
	// 流程控制（截断/重启）后的重载令牌：变化即触发生命周期 effect
	// 重新拉取历史（SSE 连接也随之重建），无需切换会话。
	const [reloadToken, setReloadToken] = useState(0);
	const [phase, setPhase] = useState<ReplyPhase>('idle');
	const phaseRef = useRef<ReplyPhase>('idle');
	const sendPendingRef = useRef<symbol | null>(null);
	const conversationKeyRef = useRef<string | null>(null);
	const [error, setError] = useState<Error | null>(null);
	// Pending subagent HITL cards projected onto this (leader) session.
	const [subagentHitl, setSubagentHitl] = useState<SubagentHitlEntry[]>([]);

	const msgsRef = useRef<Msg[]>([]);
	const currentReplyRef = useRef<Msg | null>(null);
	const abortRef = useRef<AbortController | null>(null);
	const rafRef = useRef<number | null>(null);
	// Timer that reverts ``interrupting`` back to ``idle`` if the
	// terminating REPLY_END never arrives (dropped SSE frame, etc.).
	const interruptTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

	const clearInterruptTimer = useCallback(() => {
		if (interruptTimerRef.current !== null) {
			clearTimeout(interruptTimerRef.current);
			interruptTimerRef.current = null;
		}
	}, []);

	const audioManager = useAudioManager();

	const optionsRef = useRef(options);
	useEffect(() => {
		optionsRef.current = options;
	}, [options]);
	useEffect(() => {
		phaseRef.current = phase;
	}, [phase]);
	useEffect(() => {
		conversationKeyRef.current =
			agentId !== null && sessionId !== null ? `${agentId}:${sessionId}` : null;
	}, [agentId, sessionId]);
	const scheduleUpdate = useCallback(() => {
		if (rafRef.current !== null) return;
		rafRef.current = requestAnimationFrame(() => {
			rafRef.current = null;
			setMsgs([...msgsRef.current]);
		});
	}, []);

	/** Apply a single AgentEvent to the in-progress reply. */
	const processEvent = useCallback(
		(event: AgentEvent) => {
			// Custom events are service-layer notifications, not agent
			// reply content — route them to callbacks and skip appendEvent.
			if (event.type === EventType.CUSTOM) {
				const custom = event as CustomEvent;
				if (custom.name === 'team_updated') {
					optionsRef.current?.onTeamUpdated?.();
				} else if (custom.name === 'state_updated' && custom.value) {
					optionsRef.current?.onStateUpdated?.(custom.value as Record<string, unknown>);
				} else if (custom.name === 'subagent_require_user_confirm') {
					// A team member is asking for confirmation; show (or
					// refresh) its card on this leader view. Dedup by
					// (worker_session_id, reply_id).
					const e = custom.value as unknown as SubagentHitlEntry;
					setSubagentHitl((prev) => [
						...prev.filter((x) => hitlKey(x) !== hitlKey(e)),
						e,
					]);
				} else if (custom.name === 'subagent_user_confirm_result') {
					// The member resolved (or its run ended); clear the card.
					const v = custom.value as { worker_session_id: string; reply_id: string };
					setSubagentHitl((prev) => prev.filter((x) => hitlKey(x) !== hitlKey(v)));
				}
				return;
			}
			if (event.type === EventType.REPLY_START) {
				const e = event as ReplyStartEvent;
				// A continuation (the run resuming after a confirmation or an
				// external execution result) re-emits REPLY_START with the
				// *same* reply_id. Re-point at the existing reply instead of
				// appending a second msg under that id: a duplicate would
				// collide on React keys, strand the original bubble in its
				// running state, and hide any still-pending confirmation card
				// — those are read off the tail msg, which would be the empty
				// duplicate.
				const existing = msgsRef.current.find((m) => m.id === e.reply_id);
				if (existing) {
					currentReplyRef.current = existing;
				} else {
					audioManager?.stopAllPlayback();
					const msg = AssistantMsg({ id: e.reply_id, name: e.name, content: [] });
					msgsRef.current = [...msgsRef.current, msg];
					currentReplyRef.current = msg;
				}
				clearInterruptTimer();
				phaseRef.current = 'streaming';
				setPhase('streaming');
			} else if (event.type === EventType.REPLY_END) {
				if (currentReplyRef.current) {
					appendEvent(currentReplyRef.current, event);
				}
				clearInterruptTimer();
				phaseRef.current = 'idle';
				setPhase('idle');
				currentReplyRef.current = null;
			} else if (currentReplyRef.current) {
				appendEvent(currentReplyRef.current, event);
			}

			if (event.type === EventType.REPLY_END) {
				optionsRef.current?.onArtifactActivity?.();
			} else if (event.type === EventType.TOOL_RESULT_END) {
				const e = event as ToolResultEndEvent;
				const result = currentReplyRef.current?.content.find(
					(block): block is ToolResultBlock =>
						block.type === 'tool_result' && block.id === e.tool_call_id,
				);
				if (
					e.state === 'success' &&
					result &&
					[
						'Write',
						'Edit',
						'MultiEdit',
						'Bash',
						'render_patent_figures',
						'refine_patent_figure',
						'build_patent_docx',
					].includes(result.name)
				) {
					optionsRef.current?.onArtifactActivity?.();
				}
			}

			// Route streaming audio DataBlocks to the audio manager. They still
			// flow through `appendEvent` above (which builds up `source.data`
			// in the Msg), but MessageBubble reads playback state from the
			// manager so it can show progress and autoplay on completion.
			if (audioManager) {
				if (event.type === EventType.DATA_BLOCK_START) {
					const e = event as DataBlockStartEvent;
					if (e.media_type.startsWith('audio/')) {
						audioManager.start(e.block_id, e.media_type);
					}
				} else if (event.type === EventType.DATA_BLOCK_DELTA) {
					const e = event as DataBlockDeltaEvent;
					if (e.media_type.startsWith('audio/')) {
						audioManager.append(e.block_id, e.data);
					}
				} else if (event.type === EventType.DATA_BLOCK_END) {
					const e = event as DataBlockEndEvent;
					// `end` is a no-op when the block isn't being tracked, so
					// we can call it unconditionally.
					audioManager.end(e.block_id);
				}
			}

			scheduleUpdate();
		},
		[scheduleUpdate, audioManager, clearInterruptTimer],
	);

	// ── Lifecycle: fetch history + open SSE stream ──────────────────
	useEffect(() => {
		setLoadedKey(null);
		msgsRef.current = [];
		currentReplyRef.current = null;
		setMsgs([]);
		setError(null);
		clearInterruptTimer();
		sendPendingRef.current = null;
		phaseRef.current = 'idle';
		setPhase('idle');
		setSubagentHitl([]);
		audioManager?.disposeAll();

		if (!agentId || !sessionId) return;

		const controller = new AbortController();
		abortRef.current = controller;
		let cancelled = false;

		(async () => {
			// 1. Fetch persisted history — unless this tab just created the
			// session, in which case there is provably none.
			if (takeFreshlyCreated(sessionId)) {
				if (!cancelled) setLoadedKey(`${agentId}:${sessionId}`);
			} else {
				try {
					const { messages, is_running } = await sessionApi.messages(sessionId, agentId);
					if (cancelled) return;
					msgsRef.current = messages;
					// If a reply is in flight (running on a worker) OR the
					// tail msg is parked on a pending tool_call (awaiting
					// user confirmation / external execution), initialise the
					// phase to ``streaming`` so the interrupt button is
					// available immediately — otherwise a fresh page load
					// while parked leaves the UI stuck on ``idle`` with no
					// way to abort.
					const tail = messages[messages.length - 1];
					if (is_running || hasPendingToolCall(tail)) {
						phaseRef.current = 'streaming';
						setPhase('streaming');
						if (hasPendingToolCall(tail)) {
							// Prime the ref so continuation events (which
							// arrive without a fresh REPLY_START) apply to
							// the right msg.
							currentReplyRef.current = tail ?? null;
						}
					}
					// Published synchronously, not through `scheduleUpdate`:
					// its requestAnimationFrame batching exists for
					// high-frequency streaming deltas, and deferring here
					// would let `loadedKey` below clear `loading` a frame
					// before the messages land — painting the empty-session
					// greeting over a conversation that does have history.
					// Both setters now land in the same React batch.
					setMsgs([...msgsRef.current]);
				} catch (e) {
					if (!cancelled) setError(e as Error);
					return;
				} finally {
					// Marks the load done whether it succeeded or threw —
					// an error surfaces through `error`, and leaving
					// `loading` stuck on would hide it behind a spinner
					// forever.
					if (!cancelled) setLoadedKey(`${agentId}:${sessionId}`);
				}
			}

			// 2. Open SSE long connection for live events
			try {
				for await (const event of sessionApi.streamEvents(
					sessionId,
					agentId,
					controller.signal,
				)) {
					if (cancelled) break;
					processEvent(event);
				}
			} catch (e) {
				if ((e as Error).name !== 'AbortError' && !cancelled) {
					setError(e as Error);
				}
			}
		})();

		return () => {
			cancelled = true;
			controller.abort();
			abortRef.current = null;
			clearInterruptTimer();
		};
	}, [agentId, sessionId, reloadToken, scheduleUpdate, processEvent, audioManager, clearInterruptTimer]);

	/**
	 * 任意位置重新对话（2026-09-08 v3）：调后端 truncate（归档 +
	 * 截断消息与上下文），成功后重载历史让界面立即反映截断结果。
	 *
	 * @param messageId - 截断锚点：保留该消息及其之前的全部消息。
	 * @returns 后端返回的 kept/archived 数量（调用方做 toast 提示）。
	 */
	const truncateAt = useCallback(
		async (messageId: string): Promise<{ kept: number; archived: number } | null> => {
			if (!agentId || !sessionId) return null;
			try {
				const res = await sessionApi.truncate(sessionId, agentId, messageId);
				setReloadToken((n) => n + 1);
				return { kept: res.kept_messages, archived: res.archived_messages };
			} catch (e) {
				setError(e as Error);
				return null;
			}
		},
		[agentId, sessionId],
	);

	/**
	 * 流程重启（"换个思路重做"）：上下文/摘要归零，消息历史保留。
	 * 团队 leader 会话由后端先取消全部成员运行。成功后重载历史
	 * （重启不改消息，但 state 相关的展示需要刷新）。
	 */
	const restartFlow = useCallback(async (): Promise<boolean> => {
		if (!agentId || !sessionId) return false;
		try {
			await sessionApi.restart(sessionId, agentId);
			setReloadToken((n) => n + 1);
			return true;
		} catch (e) {
			setError(e as Error);
			return false;
		}
	}, [agentId, sessionId]);

	/**
	 * Send a user message. Locks the session before appending the message
	 * optimistically, then fires a ``POST /chat/`` trigger. A rejected
	 * trigger removes that local message; accepted events arrive via the
	 * already-open SSE connection.
	 *
	 * @param content - The message content blocks.
	 */
	const send = useCallback(
		async (content: ContentBlock[]) => {
			if (!agentId || !sessionId) return false;
			if (sendPendingRef.current !== null || phaseRef.current !== 'idle') return false;

			const submission = Symbol(sessionId);
			const conversationKey = `${agentId}:${sessionId}`;
			sendPendingRef.current = submission;
			phaseRef.current = 'streaming';
			setPhase('streaming');

			const userMsg = UserMsg({ name: 'user', content });
			msgsRef.current = [...msgsRef.current, userMsg];
			scheduleUpdate();

			try {
				await chatApi.trigger({
					agent_id: agentId,
					session_id: sessionId,
					input: userMsg,
				});
			} catch (e) {
				if (conversationKeyRef.current === conversationKey) {
					msgsRef.current = msgsRef.current.filter((msg) => msg.id !== userMsg.id);
					scheduleUpdate();
					// A conflict means another tab or client owns a live run. Keep
					// the stop control visible instead of flashing an enabled input.
					if (!(e instanceof ApiError && e.status === 409)) {
						phaseRef.current = 'idle';
						setPhase('idle');
					}
					setError(e as Error);
				}
				return false;
			} finally {
				if (sendPendingRef.current === submission) sendPendingRef.current = null;
			}
			return true;
		},
		[agentId, sessionId, scheduleUpdate],
	);

	const waitForReplyIdle = useCallback(async () => {
		let sawStreaming = false;
		const startedAt = Date.now();
		const deadline = Date.now() + 10 * 60 * 1000;
		while (Date.now() < deadline) {
			if (phaseRef.current === 'streaming' || phaseRef.current === 'interrupting') sawStreaming = true;
			// A very short reply can start and finish between polling ticks;
			// after a small grace period, idle is also a valid completion.
			if (phaseRef.current === 'idle' && (sawStreaming || Date.now() - startedAt > 1000)) return;
			await new Promise((resolve) => setTimeout(resolve, 100));
		}
		throw new Error('批次处理等待超时');
	}, []);

	const sendPatentExtractionBatch = useCallback(
		async (content: ContentBlock[]) => {
			const chunks = splitPatentExtractionContent(content);
			if (chunks.length === 1) return send(content);
			for (const chunk of chunks) {
				if (!(await send(chunk))) return false;
				await waitForReplyIdle();
			}
			return true;
		},
		[send, waitForReplyIdle],
	);

	const sendWithBatching = useCallback(
		async (content: ContentBlock[]) => {
			if (optionsRef.current?.batchPatentExtraction) {
				await sendPatentExtractionBatch(content);
				return;
			}
			await send(content);
		},
		[send, sendPatentExtractionBatch],
	);

	/**
	 * Confirm or deny a tool call (human-in-the-loop). Fires a
	 * ``POST /chat/`` with a ``UserConfirmResultEvent``; events
	 * arrive via SSE.
	 *
	 * @param toolCall - The tool call block to confirm/deny.
	 * @param confirm - Whether the user confirmed.
	 * @param replyId - The reply id the tool call belongs to.
	 * @param rules - Optional permission rules to attach.
	 */
	const onUserConfirm = useCallback(
		async (
			toolCall: ToolCallBlock,
			confirm: boolean,
			replyId: string,
			rules?: ToolCallBlock['suggested_rules'],
		) => {
			if (!agentId || !sessionId) return;

			// Restore the ref so continuation events (no REPLY_START)
			// have a target.
			currentReplyRef.current = msgsRef.current.find((m) => m.id === replyId) ?? null;

			const event: UserConfirmResultEvent = {
				type: EventType.USER_CONFIRM_RESULT,
				id: uuid(),
				created_at: new Date().toISOString(),
				reply_id: replyId,
				confirm_results: [
					{ confirmed: confirm, tool_call: toolCall, rules: rules ?? null },
				],
			};

			try {
				await chatApi.trigger({
					agent_id: agentId,
					session_id: sessionId,
					input: event,
				});
			} catch (e) {
				setError(e as Error);
				throw e;
			}
		},
		[agentId, sessionId],
	);

	/** Abort the current SSE connection. */
	const abort = useCallback(() => {
		abortRef.current?.abort();
	}, []);

	/**
	 * Request interruption of the in-progress reply (running or parked
	 * on HITL). Optimistically moves ``phase`` to ``interrupting`` so
	 * the UI can disable the Stop button; the phase reverts to
	 * ``idle`` when the backend's terminating ``ReplyEndEvent``
	 * arrives via SSE (or after a 10s safety timeout, in case that
	 * event is lost).
	 *
	 * Backend contract:
	 * - 202: interrupt was accepted (cancel signal broadcast for a
	 *   running reply, or wakeup enqueued for a parked one). The
	 *   resulting ``ReplyEndEvent`` arrives through the SSE stream and
	 *   drives the phase transition.
	 * - Idle sessions are a silent no-op at the agent layer, so
	 *   spamming this callback is safe.
	 */
	const interrupt = useCallback(async () => {
		if (!agentId || !sessionId) return;
		// Only escalate to ``interrupting`` if a reply is actually in
		// flight; if we're already idle (SSE completed just before the
		// click) leave the phase alone.
		setPhase((prev) => (prev === 'streaming' ? 'interrupting' : prev));
		clearInterruptTimer();
		interruptTimerRef.current = setTimeout(() => {
			interruptTimerRef.current = null;
			setPhase((prev) => (prev === 'interrupting' ? 'idle' : prev));
		}, INTERRUPT_TIMEOUT_MS);
		try {
			await sessionApi.interrupt(sessionId, agentId);
		} catch (e) {
			clearInterruptTimer();
			setPhase((prev) => (prev === 'interrupting' ? 'idle' : prev));
			setError(e as Error);
		}
	}, [agentId, sessionId, clearInterruptTimer]);

	/**
	 * Confirm or deny a tool call that a *team member* is awaiting,
	 * from this leader view (design §3.6 — backend routing).
	 *
	 * The result is POSTed to the **leader** session (the
	 * ``(agentId, sessionId)`` this hook is bound to), NOT the worker.
	 * The backend resolves ``reply_id`` → worker session via the
	 * leader's pending hash and forwards the event to the worker's
	 * continuation. The client never addresses the worker directly —
	 * ``entry.worker_*`` ids are used only for local dedup / clearing.
	 *
	 * @param entry - The pending subagent HITL entry being resolved.
	 * @param toolCall - The tool call block to confirm/deny.
	 * @param confirm - Whether the user confirmed.
	 * @param rules - Optional permission rules to attach.
	 */
	const onSubagentConfirm = useCallback(
		async (
			entry: SubagentHitlEntry,
			toolCall: ToolCallBlock,
			confirm: boolean,
			rules?: ToolCallBlock['suggested_rules'],
		) => {
			if (!agentId || !sessionId) return;

			const event: UserConfirmResultEvent = {
				type: EventType.USER_CONFIRM_RESULT,
				id: uuid(),
				created_at: new Date().toISOString(),
				reply_id: entry.reply_id, // worker's reply_id; backend maps it
				confirm_results: [
					{ confirmed: confirm, tool_call: toolCall, rules: rules ?? null },
				],
			};

			try {
				// Post to the leader front door — backend routes to the
				// worker session (§3.6). Do NOT address the worker here.
				await chatApi.trigger({
					agent_id: agentId,
					session_id: sessionId,
					input: event,
				});
			} catch (e) {
				setError(e as Error);
				// Rethrow so the card can re-enable itself and be retried.
				throw e;
			}

			// Drop only the call just answered — an entry can carry several
			// pending tool calls, and clearing the whole entry would take the
			// unanswered siblings' cards down with it. The backend's clear
			// event removes whatever is left.
			setSubagentHitl((prev) =>
				prev.flatMap((x) => {
					if (hitlKey(x) !== hitlKey(entry)) return [x];
					const remaining = (x.event.tool_calls ?? []).filter(
						(tc) => tc.id !== toolCall.id,
					);
					return remaining.length > 0
						? [{ ...x, event: { ...x.event, tool_calls: remaining } }]
						: [];
				}),
			);
		},
		[agentId, sessionId],
	);

	const currentKey = agentId !== null && sessionId !== null ? `${agentId}:${sessionId}` : null;
	const ownsConversation = currentKey !== null && loadedKey === currentKey;
	const loading = currentKey !== null && !ownsConversation;

	return {
		msgs: ownsConversation ? msgs : [],
		loading,
		phase: ownsConversation ? phase : ('idle' as ReplyPhase),
		error: ownsConversation ? error : null,
		send: sendWithBatching,
		onUserConfirm,
		onSubagentConfirm,
		subagentHitl: ownsConversation ? subagentHitl : [],
		abort,
		interrupt,
		truncateAt,
		restartFlow,
	};
}
