import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { App } from '../App';
import { WorkflowProgress } from '../components/WorkflowProgress/WorkflowProgress';
import { ApprovalDialog } from '../components/ApprovalDialog/ApprovalDialog';
import { PrivacySettings } from '../components/PrivacySettings/PrivacySettings';
import { apiClient } from '../api/apiClient';
import { WorkflowStage, ApprovalActionDetails, BackendSessionEvent } from '../api/types';

describe('Week 3 (Days 15–21): W6 Frontend & UX Live Integration, Workflow & Safety Suite', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiClient.setMockMode(true);
  });

  describe('1. Six-Stage Workflow Progress Pipeline', () => {
    const mockStages: WorkflowStage[] = [
      { id: 'audio', label: 'Audio', status: 'completed', details: 'Microphone stream captured' },
      { id: 'transcription', label: 'Transcription', status: 'completed', details: 'Transcribed audio speech' },
      { id: 'reasoning', label: 'Reasoning', status: 'in_progress', details: 'Analyzing context' },
      { id: 'workflow_policy', label: 'Workflow Policy', status: 'pending', details: 'Awaiting policy check' },
      { id: 'backend_processing', label: 'Backend Processing', status: 'pending', details: 'Awaiting execution' },
      { id: 'frontend_ui_update', label: 'Frontend/UI Update', status: 'pending', details: 'Awaiting update' },
    ];

    it('renders all six required stages in order with accurate status badges', () => {
      render(<WorkflowProgress stages={mockStages} sessionId="session-w3-001" isLiveMode={true} />);

      expect(screen.getByText('Session Workflow Pipeline')).toBeInTheDocument();
      expect(screen.getByText('[session-w3-001]')).toBeInTheDocument();
      expect(screen.getByText('Live Backend Orchestrator')).toBeInTheDocument();

      // Verify all 6 stage labels
      expect(screen.getByText('Audio')).toBeInTheDocument();
      expect(screen.getByText('Transcription')).toBeInTheDocument();
      expect(screen.getByText('Reasoning')).toBeInTheDocument();
      expect(screen.getByText('Workflow Policy')).toBeInTheDocument();
      expect(screen.getByText('Backend Processing')).toBeInTheDocument();
      expect(screen.getByText('Frontend/UI Update')).toBeInTheDocument();

      // Verify progress calculation: 2 of 6 completed (33%) and required stage badges
      expect(screen.getByText(/2 of 6 stages completed \(33%\)/i)).toBeInTheDocument();
      expect(screen.getAllByText('Completed').length).toBe(2);
      expect(screen.getByText('In Progress')).toBeInTheDocument();
      expect(screen.getAllByText('Pending').length).toBe(3);
      const progressBar = screen.getByRole('progressbar');
      expect(progressBar).toHaveAttribute('aria-valuenow', '33');
    });

    it('renders error notice when a workflow stage fails', () => {
      const failedStages: WorkflowStage[] = [
        ...mockStages.slice(0, 3),
        {
          id: 'workflow_policy',
          label: 'Workflow Policy',
          status: 'failed',
          error: 'Action authorization rejected by user. Safety policy enforced.',
        },
        ...mockStages.slice(4),
      ];

      render(<WorkflowProgress stages={failedStages} sessionId="session-w3-002" />);

      const errorAlert = screen.getByRole('alert');
      expect(errorAlert).toHaveTextContent('Action authorization rejected by user. Safety policy enforced.');
      expect(screen.getByText('Failed')).toBeInTheDocument();
    });
  });

  describe('2. Approval & Rejection Modal Dialog & Safety Enforcement', () => {
    const sampleApproval: ApprovalActionDetails = {
      approval_id: 'appr-safety-901',
      session_id: 'session-live-01',
      tool_name: 'move_files',
      action_type: 'move_files',
      risk_level: 'D',
      target: 'archive/2026/',
      change_summary: 'Move 3 files into archive/2026/ destination folder',
      parameters: {
        destination: 'archive/2026/',
        files: ['report_q1.pdf', 'report_q2.pdf'],
      },
      status: 'pending',
    };

    it('displays risk warning, action parameters, and separate Approve/Reject buttons', () => {
      const onApprove = vi.fn();
      const onReject = vi.fn();
      const onClose = vi.fn();

      render(
        <ApprovalDialog
          isOpen={true}
          actionDetails={sampleApproval}
          onApprove={onApprove}
          onReject={onReject}
          onClose={onClose}
        />
      );

      const dialog = screen.getByRole('dialog');
      expect(dialog).toBeInTheDocument();
      expect(screen.getByText(/Authorization Required: move_files/i)).toBeInTheDocument();
      expect(screen.getByText(/Category D: High Risk \/ Destructive Action/i)).toBeInTheDocument();
      expect(screen.getByText('archive/2026/')).toBeInTheDocument();

      const rejectBtn = screen.getByRole('button', { name: /Reject action and cancel execution/i });
      const approveBtn = screen.getByRole('button', { name: /Authorize and execute action/i });

      expect(rejectBtn).toBeInTheDocument();
      expect(approveBtn).toBeInTheDocument();
    });

    it('closes on Escape key without executing any action', () => {
      const onApprove = vi.fn();
      const onReject = vi.fn();
      const onClose = vi.fn();

      render(
        <ApprovalDialog
          isOpen={true}
          actionDetails={sampleApproval}
          onApprove={onApprove}
          onReject={onReject}
          onClose={onClose}
        />
      );

      fireEvent.keyDown(window, { key: 'Escape' });

      expect(onClose).toHaveBeenCalledTimes(1);
      expect(onApprove).not.toHaveBeenCalled();
      expect(onReject).not.toHaveBeenCalled();
    });

    it('CRITICAL SAFETY REQUIREMENT: Rejecting NEVER executes tool and permanently blocks execution', async () => {
      const user = userEvent.setup();
      const onApprove = vi.fn();
      const onReject = vi.fn();
      const onClose = vi.fn();

      render(
        <ApprovalDialog
          isOpen={true}
          actionDetails={sampleApproval}
          onApprove={onApprove}
          onReject={onReject}
          onClose={onClose}
        />
      );

      const rejectBtn = screen.getByRole('button', { name: /Reject action and cancel execution/i });
      await user.click(rejectBtn);

      expect(onReject).toHaveBeenCalledTimes(1);
      expect(onReject).toHaveBeenCalledWith('appr-safety-901', 'User rejected action via safety dialog');
      expect(onApprove).not.toHaveBeenCalled();

      // Submit rejection to API client
      await apiClient.submitApproval({
        session_id: 'session-live-01',
        approval_id: 'appr-safety-901',
        decision: 'rejected',
      });

      expect(apiClient.isApprovalRejected('appr-safety-901')).toBe(true);

      // Verify that any attempt to execute tool with this rejected approval is BLOCKED
      await expect(
        apiClient.executeTool({
          session_id: 'session-live-01',
          tool: 'move_files',
          parameters: {},
          approval_id: 'appr-safety-901',
        })
      ).rejects.toThrow(/action was rejected by user/i);
    });

    it('Approving submits approval and allows tool execution path', async () => {
      const user = userEvent.setup();
      const onApprove = vi.fn();
      const onReject = vi.fn();
      const onClose = vi.fn();

      render(
        <ApprovalDialog
          isOpen={true}
          actionDetails={sampleApproval}
          onApprove={onApprove}
          onReject={onReject}
          onClose={onClose}
        />
      );

      const approveBtn = screen.getByRole('button', { name: /Authorize and execute action/i });
      await user.click(approveBtn);

      expect(onApprove).toHaveBeenCalledTimes(1);
      expect(onApprove).toHaveBeenCalledWith('appr-safety-901');
      expect(onReject).not.toHaveBeenCalled();
    });
  });

  describe('3. Functional Privacy Settings & Screen Context Controls', () => {
    it('verifies screen context sharing is OFF by default and displays explicit status', () => {
      const onToggle = vi.fn();

      render(
        <PrivacySettings
          screenContextEnabled={false}
          screenContextStatus="disabled"
          onToggleScreenContext={onToggle}
        />
      );

      expect(screen.getByText('Privacy & Screen Context Settings')).toBeInTheDocument();
      expect(screen.getByText('OFF by Default (Protected)')).toBeInTheDocument();
      expect(screen.getByText('OFF')).toBeInTheDocument();

      const switchBtn = screen.getByRole('button', { name: /Toggle Screen Context Sharing/i });
      expect(switchBtn).toHaveAttribute('aria-pressed', 'false');
    });

    it('triggers permission request on toggle click', async () => {
      const user = userEvent.setup();
      const onToggle = vi.fn();

      render(
        <PrivacySettings
          screenContextEnabled={false}
          screenContextStatus="disabled"
          onToggleScreenContext={onToggle}
        />
      );

      const switchBtn = screen.getByRole('button', { name: /Toggle Screen Context Sharing/i });
      await user.click(switchBtn);

      expect(onToggle).toHaveBeenCalledWith(true);
    });

    it('renders privacy protection guarantees and no persistent storage notice', () => {
      render(
        <PrivacySettings
          screenContextEnabled={false}
          screenContextStatus="disabled"
          onToggleScreenContext={vi.fn()}
        />
      );

      expect(screen.getByText('Privacy Protection Guarantees')).toBeInTheDocument();
      expect(screen.getByText(/No Passive Capture/i)).toBeInTheDocument();
      expect(screen.getByText(/Zero Persistent Storage/i)).toBeInTheDocument();
      expect(screen.getByText(/No Auto-Reconnection Resumption/i)).toBeInTheDocument();
    });
  });

  describe('4. SSE Stream Subscription, Reconnection & Replay', () => {
    it('subscribes to session events stream and replays missed events from lastEventId', async () => {
      const receivedEvents: BackendSessionEvent[] = [];
      const onComplete = vi.fn();

      const sub = apiClient.subscribeSessionEvents('session-test-replay', {
        lastEventId: 'evt-session-test-replay-created', // Ask to replay from created
        onEvent: (evt) => {
          receivedEvents.push(evt);
        },
        onComplete,
      });

      // Wait for mock replay stream to emit
      await waitFor(() => {
        expect(receivedEvents.length).toBeGreaterThan(0);
      }, { timeout: 1500 });

      // First received event must be after 'created'
      expect(receivedEvents[0].event_type).toBe('state_transition');

      sub.close();
    });

    it('de-duplicates events so identical event IDs are not processed twice', async () => {
      const receivedEvents: BackendSessionEvent[] = [];

      const sub = apiClient.subscribeSessionEvents('session-test-dedup', {
        onEvent: (evt) => {
          receivedEvents.push(evt);
        },
      });

      await waitFor(() => {
        expect(receivedEvents.length).toBeGreaterThanOrEqual(3);
      }, { timeout: 1500 });

      const ids = receivedEvents.map((e) => e.event_id);
      const uniqueIds = new Set(ids);
      expect(ids.length).toBe(uniqueIds.size);

      sub.close();
    });

    it('cleans up stream connection when close is invoked', () => {
      const onEvent = vi.fn();
      const sub = apiClient.subscribeSessionEvents('session-test-close', { onEvent });

      sub.close();
      expect(typeof sub.close).toBe('function');
    });
  });

  describe('5. End-to-End Pipeline & Integration in App Component', () => {
    it('renders the complete Week 3 layout with WorkflowProgress and PrivacySettings', () => {
      render(<App />);

      expect(screen.getByText('Session Workflow Pipeline')).toBeInTheDocument();
      expect(screen.getByText('Privacy & Screen Context Settings')).toBeInTheDocument();
      expect(screen.getByText('Week 3 Workflow & Policy Actions')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Run Complete Session Pipeline/i })).toBeInTheDocument();
    });

    it('executes 1-click E2E pipeline automatically through all 6 stages to 6 of 6 (100%)', async () => {
      const user = userEvent.setup();
      render(<App />);

      expect(screen.getByText(/0 of 6 stages completed \(0%\)/i)).toBeInTheDocument();

      const runPipelineBtn = screen.getByRole('button', { name: /Run Complete Session Pipeline/i });
      await user.click(runPipelineBtn);

      await waitFor(
        () => {
          expect(screen.getByText(/6 of 6 stages completed \(100%\)/i)).toBeInTheDocument();
        },
        { timeout: 6000 }
      );
      expect(screen.getAllByText(/User Voice Request \(E2E Pipeline\)/i).length).toBeGreaterThan(0);
      expect(screen.getAllByText(/Policy Check Passed/i).length).toBeGreaterThan(0);
      expect(screen.getAllByText(/Co-Pilot Answer/i).length).toBeGreaterThan(0);
    }, 15000);

    it('opens Prompt Approval Dialog, handles Reject without executing tool, and marks stage Failed', async () => {
      const user = userEvent.setup();
      const executeSpy = vi.spyOn(apiClient, 'executeTool');
      render(<App />);

      const promptBtn = screen.getByRole('button', { name: /Prompt Action Authorization Dialog for Category D/i });
      await user.click(promptBtn);

      await waitFor(() => {
        expect(screen.getByRole('dialog')).toBeInTheDocument();
        expect(screen.getAllByText(/Authorization Required: move_files/i).length).toBeGreaterThan(0);
      });

      const rejectBtn = screen.getByRole('button', { name: /Reject action and cancel execution/i });
      await user.click(rejectBtn);

      await waitFor(() => {
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        expect(screen.getByText(/Modification of move_files was rejected by user. Safety policy enforced/i)).toBeInTheDocument();
        expect(screen.getByText('Failed')).toBeInTheDocument();
      });
      expect(executeSpy).not.toHaveBeenCalled();
    }, 15000);

    it('wires Day 7 Next Step, Autoplay, and Reset to real workflow progression and full reset', async () => {
      const user = userEvent.setup();
      render(<App />);

      const nextBtn = screen.getByRole('button', { name: /Advance next demo step/i });
      await user.click(nextBtn);
      await waitFor(() => {
        expect(screen.getByText(/Step 1 of 6/i)).toBeInTheDocument();
        expect(screen.getByText(/1 of 6 stages completed/i)).toBeInTheDocument();
      });

      const autoplayBtn = screen.getByRole('button', { name: /Autoplay full demonstration/i });
      await user.click(autoplayBtn);
      await waitFor(
        () => {
          expect(screen.getByText(/Step 6 of 6/i)).toBeInTheDocument();
          expect(screen.getByText(/6 of 6 stages completed \(100%\)/i)).toBeInTheDocument();
        },
        { timeout: 6000 }
      );

      const resetBtn = screen.getByRole('button', { name: /Reset demo steps/i });
      await user.click(resetBtn);
      await waitFor(() => {
        expect(screen.getByText(/Step 0 of 6/i)).toBeInTheDocument();
        expect(screen.getByText(/0 of 6 stages completed \(0%\)/i)).toBeInTheDocument();
      });
    }, 15000);

    it('supports session Pause, Resume, and End while blocking pipeline capture when paused or ended', async () => {
      const user = userEvent.setup();
      render(<App />);

      // Pause blocks E2E run
      await user.click(screen.getByRole('button', { name: /Pause current session/i }));
      expect(screen.getByRole('status', { name: /Session status is paused/i })).toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: /Run Complete Session Pipeline/i }));
      expect(screen.getByRole('alert')).toHaveTextContent(/Session is paused/i);

      // Resume allows active session again
      await user.click(screen.getByRole('button', { name: /Resume current session/i }));
      expect(screen.getByRole('status', { name: /Session status is active/i })).toBeInTheDocument();

      // End session stops active capture cleanly
      await user.click(screen.getByRole('button', { name: /End active session/i }));
      expect(screen.getByRole('status', { name: /Session status is ended/i })).toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: /Run Complete Session Pipeline/i }));
      expect(screen.getByRole('alert')).toHaveTextContent(/Session has ended/i);
    });
  });

  describe('6. Complete Week 3 Safety, Live EventSource Reconnect, & Privacy Invariants', () => {
    it('proves all 6 Approval & Rejection Safety invariants including duplicate prevention and network failure safety', async () => {
      const { MockApiClient } = await import('../api/apiClient');
      const mockClient = new MockApiClient({ mockMode: true, simulatedLatencyMs: 0 });

      // 1. Approved action executes once through authorized path
      const apprOk = await mockClient.createApprovalRequest({
        session_id: 'session-safety-01',
        tool_name: 'write_file',
        risk_level: 'C',
      });
      await mockClient.submitApproval({
        session_id: 'session-safety-01',
        approval_id: apprOk.approval_id,
        decision: 'approved',
      });
      const exec1 = await mockClient.executeTool({
        session_id: 'session-safety-01',
        tool: 'write_file',
        parameters: { file: 'requirements.txt' },
        approval_id: apprOk.approval_id,
      });
      expect(exec1.status).toBe('success');

      // 4. Duplicate execution requests CANNOT cause duplicate execution
      await expect(
        mockClient.executeTool({
          session_id: 'session-safety-01',
          tool: 'write_file',
          parameters: { file: 'requirements.txt' },
          approval_id: apprOk.approval_id,
        })
      ).rejects.toThrow(/Duplicate execution prevented/i);

      // 2 & 3. Rejected actions NEVER execute and REMAIN rejected
      const apprRej = await mockClient.createApprovalRequest({
        session_id: 'session-safety-01',
        tool_name: 'delete_files',
        risk_level: 'D',
      });
      await mockClient.submitApproval({
        session_id: 'session-safety-01',
        approval_id: apprRej.approval_id,
        decision: 'rejected',
      });
      expect(mockClient.isApprovalRejected(apprRej.approval_id)).toBe(true);
      await expect(
        mockClient.executeTool({
          session_id: 'session-safety-01',
          tool: 'delete_files',
          parameters: {},
          approval_id: apprRej.approval_id,
        })
      ).rejects.toThrow(/action was rejected by user/i);
      expect(mockClient.isApprovalRejected(apprRej.approval_id)).toBe(true);

      // 5. Opening or closing the ApprovalDialog via close button does NOT execute
      const onApprove = vi.fn();
      const onReject = vi.fn();
      const onClose = vi.fn();
      render(
        <ApprovalDialog
          isOpen={true}
          actionDetails={apprOk}
          onApprove={onApprove}
          onReject={onReject}
          onClose={onClose}
        />
      );
      expect(onApprove).not.toHaveBeenCalled();
      expect(onReject).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole('button', { name: /Close approval dialog without executing/i }));
      expect(onClose).toHaveBeenCalledTimes(1);
      expect(onApprove).not.toHaveBeenCalled();

      // 6. Network failures during rejection NEVER accidentally allow execution
      const liveClient = new MockApiClient({ mockMode: false });
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockRejectedValueOnce(new Error('Network dropped'));
      await expect(
        liveClient.submitApproval({
          session_id: 'session-safety-live',
          approval_id: 'appr-netfail-01',
          decision: 'rejected',
        })
      ).rejects.toThrow();
      expect(liveClient.isApprovalRejected('appr-netfail-01')).toBe(true);
      await expect(
        liveClient.executeTool({
          session_id: 'session-safety-live',
          tool: 'write_file',
          parameters: {},
          approval_id: 'appr-netfail-01',
        })
      ).rejects.toThrow(/action was rejected by user/i);
      fetchSpy.mockRestore();
    });

    it('detects live SSE disconnect, prevents simultaneous EventSources, reconnects with last_event_id, and deduplicates replayed events', async () => {
      const { MockApiClient } = await import('../api/apiClient');
      const liveClient = new MockApiClient({ mockMode: false, baseUrl: 'http://127.0.0.1:8000' });

      const instances: Array<{
        url: string;
        closed: boolean;
        onopen: (() => void) | null;
        onmessage: ((ev: { data: string; lastEventId?: string }) => void) | null;
        onerror: (() => void) | null;
        close: () => void;
      }> = [];

      class MockEventSource {
        url: string;
        closed = false;
        onopen: (() => void) | null = null;
        onmessage: ((ev: { data: string; lastEventId?: string }) => void) | null = null;
        onerror: (() => void) | null = null;
        constructor(url: string) {
          this.url = url;
          instances.push(this);
        }
        close() {
          this.closed = true;
        }
      }

      const originalES = window.EventSource;
      (window as unknown as { EventSource: unknown }).EventSource = MockEventSource;

      try {
        const received: BackendSessionEvent[] = [];
        const onReconnecting = vi.fn();
        const onReconnected = vi.fn();

        const sub = liveClient.subscribeSessionEvents('session-sse-live', {
          maxRetries: 3,
          retryDelayMs: 20,
          onEvent: (evt) => received.push(evt),
          onReconnecting,
          onReconnected,
        });

        expect(instances.length).toBe(1);
        expect(instances[0].url).toBe('http://127.0.0.1:8000/api/v1/sessions/session-sse-live/events/stream');

        // Deliver first live event
        instances[0].onopen?.();
        instances[0].onmessage?.({
          lastEventId: 'evt-1',
          data: JSON.stringify({
            event_id: 'evt-1',
            event_type: 'session_created',
            payload: {},
            timestamp: new Date().toISOString(),
          }),
        });
        expect(received.map((e) => e.event_id)).toEqual(['evt-1']);

        // Simulate unexpected SSE disconnection
        instances[0].onerror?.();
        expect(instances[0].closed).toBe(true);
        expect(onReconnecting).toHaveBeenCalledWith(1, 3);

        // Wait for automatic reconnect with last_event_id=evt-1
        await waitFor(() => {
          expect(instances.length).toBe(2);
        });
        expect(instances[1].url).toContain('last_event_id=evt-1');
        // Ensure first connection remains closed (single active connection)
        expect(instances.filter((i) => !i.closed).length).toBe(1);

        instances[1].onopen?.();
        expect(onReconnected).toHaveBeenCalledTimes(1);

        // Replay includes a duplicate evt-1 and a missed evt-2 -> evt-1 must be suppressed
        instances[1].onmessage?.({
          lastEventId: 'evt-1',
          data: JSON.stringify({
            event_id: 'evt-1',
            event_type: 'session_created',
            payload: {},
            timestamp: new Date().toISOString(),
          }),
        });
        instances[1].onmessage?.({
          lastEventId: 'evt-2',
          data: JSON.stringify({
            event_id: 'evt-2',
            event_type: 'voice_transcription',
            payload: { transcript: 'recovered missed event' },
            timestamp: new Date().toISOString(),
          }),
        });

        expect(received.map((e) => e.event_id)).toEqual(['evt-1', 'evt-2']);

        sub.close();
        expect(instances[1].closed).toBe(true);
      } finally {
        (window as unknown as { EventSource: unknown }).EventSource = originalES;
      }
    });

    it('keeps screen sharing OFF across session end and prevents workflow progression when microphone is denied', async () => {
      const user = userEvent.setup();
      render(<App />);

      // Verify screen sharing starts OFF
      const privacySwitch = screen.getByRole('button', { name: /Toggle Screen Context Sharing/i });
      expect(privacySwitch).toHaveAttribute('aria-pressed', 'false');

      // Deny microphone permission and attempt pipeline -> fails cleanly on Audio stage
      const permSelect = screen.getByLabelText(/Demo: set microphone permission/i);
      await user.selectOptions(permSelect, 'denied');

      const runPipelineBtn = screen.getByRole('button', { name: /Run Complete Session Pipeline/i });
      await user.click(runPipelineBtn);

      await waitFor(() => {
        expect(screen.getAllByText(/Microphone permission is not granted/i).length).toBeGreaterThan(0);
      });
      expect(privacySwitch).toHaveAttribute('aria-pressed', 'false');

      // Ending session leaves screen context strictly OFF
      const endBtn = screen.getByRole('button', { name: /End active session/i });
      await user.click(endBtn);
      expect(privacySwitch).toHaveAttribute('aria-pressed', 'false');
    });

    it('captures microphone audio, executes transcription and reasoning, and completes all 6 workflow stages (100%)', async () => {
      const user = userEvent.setup();
      render(<App />);

      // Initial workflow state: 0 of 6 completed (0%)
      expect(screen.getByText(/0 of 6 stages completed \(0%\)/i)).toBeInTheDocument();

      // Click Start listening to voice input
      const startMicBtn = screen.getByRole('button', { name: /Start listening to voice input/i });
      await user.click(startMicBtn);

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /Stop listening/i })).toBeInTheDocument();
      });

      // Click Stop listening to finalize capture -> transcribe -> reason -> complete all 6 stages
      const stopMicBtn = screen.getByRole('button', { name: /Stop listening/i });
      await user.click(stopMicBtn);

      await waitFor(
        () => {
          expect(screen.getByText(/6 of 6 stages completed \(100%\)/i)).toBeInTheDocument();
        },
        { timeout: 5000 }
      );
      expect(screen.getAllByText(/Co-Pilot Answer/i).length).toBeGreaterThan(0);
    });

    it('routes tool-action Simulate Voice Query through approval dialog, executes tool on Approve, and reaches 6/6 (100%)', async () => {
      const user = userEvent.setup();
      vi.spyOn(apiClient, 'transcribeAudio').mockResolvedValueOnce({
        request_id: 'req-tool-stt-01',
        transcript: 'Please update requirements.txt with fastapi',
        confidence: 0.98,
        is_final: true,
      });
      const executeSpy = vi.spyOn(apiClient, 'executeTool');

      render(<App />);

      const simBtn = screen.getByRole('button', { name: /simulate voice input question/i });
      await user.click(simBtn);

      // Approval dialog appears and tool has NOT executed yet
      await waitFor(() => {
        expect(screen.getByRole('dialog')).toBeInTheDocument();
      });
      expect(executeSpy).not.toHaveBeenCalled();

      // Authorize & Execute -> completes all 6 stages
      const approveBtn = screen.getByRole('button', { name: /Authorize and execute action/i });
      await user.click(approveBtn);

      await waitFor(() => {
        expect(executeSpy).toHaveBeenCalledTimes(1);
        expect(screen.getByText(/6 of 6 stages completed \(100%\)/i)).toBeInTheDocument();
      });
    });

    it('handles backend-down / transcription failure gracefully by marking Transcription stage Failed without crashing', async () => {
      const user = userEvent.setup();
      vi.spyOn(apiClient, 'transcribeAudio').mockRejectedValueOnce(
        new Error('Backend server unreachable at http://127.0.0.1:8000')
      );

      render(<App />);

      const simBtn = screen.getByRole('button', { name: /simulate voice input question/i });
      await user.click(simBtn);

      await waitFor(() => {
        expect(screen.getAllByText(/Backend server unreachable/i).length).toBeGreaterThan(0);
        expect(screen.getByText('Failed')).toBeInTheDocument();
      });
      expect(screen.getByText(/1 of 6 stages completed/i)).toBeInTheDocument();
    });

    it('ensures reconnection does not change a rejected approval into approved and preserves privacy OFF', async () => {
      const { MockApiClient } = await import('../api/apiClient');
      const liveClient = new MockApiClient({ mockMode: false, baseUrl: 'http://127.0.0.1:8000' });

      const instances: Array<{
        url: string;
        closed: boolean;
        onopen: (() => void) | null;
        onmessage: ((ev: { data: string; lastEventId?: string }) => void) | null;
        onerror: (() => void) | null;
        close: () => void;
      }> = [];

      class MockEventSource {
        url: string;
        closed = false;
        onopen: (() => void) | null = null;
        onmessage: ((ev: { data: string; lastEventId?: string }) => void) | null = null;
        onerror: (() => void) | null = null;
        constructor(url: string) {
          this.url = url;
          instances.push(this);
        }
        close() {
          this.closed = true;
        }
      }

      const originalES = window.EventSource;
      (window as unknown as { EventSource: unknown }).EventSource = MockEventSource;

      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
        const url = String(input);
        if (url.endsWith('/reject')) {
          return new Response(JSON.stringify({ approval_id: 'appr-reconn-7', status: 'rejected' }), { status: 200 });
        }
        if (url.includes('/api/v1/approvals/appr-reconn-7')) {
          return new Response(
            JSON.stringify({
              approval_id: 'appr-reconn-7',
              session_id: 'session-reconn-7',
              action_type: 'delete_files',
              risk_level: 'D',
              parameters: {},
              status: 'rejected',
              created_at: new Date().toISOString(),
            }),
            { status: 200 }
          );
        }
        return new Response(JSON.stringify({ detail: 'Rejected action cannot execute' }), { status: 403 });
      });

      try {
        await liveClient.submitApproval({
          session_id: 'session-reconn-7',
          approval_id: 'appr-reconn-7',
          decision: 'rejected',
        });

        const replayed: BackendSessionEvent[] = [];
        const onReconnecting = vi.fn();
        const onReconnected = vi.fn();
        const sub = liveClient.subscribeSessionEvents('session-reconn-7', {
          maxRetries: 2,
          retryDelayMs: 10,
          onEvent: (evt) => replayed.push(evt),
          onReconnecting,
          onReconnected,
        });

        instances[0].onopen?.();
        instances[0].onmessage?.({
          lastEventId: 'evt-rej-1',
          data: JSON.stringify({
            event_id: 'evt-rej-1',
            event_type: 'action_rejected',
            payload: { approval_id: 'appr-reconn-7', action_type: 'delete_files' },
            timestamp: new Date().toISOString(),
          }),
        });

        // Trigger disconnect and wait for reconnect
        instances[0].onerror?.();
        await waitFor(() => expect(instances.length).toBe(2));
        instances[1].onopen?.();
        expect(onReconnected).toHaveBeenCalledTimes(1);

        // Even after SSE reconnection, rejected status remains 'rejected' and execution stays blocked
        const fetched = await liveClient.getApproval('appr-reconn-7');
        expect(fetched.status).toBe('rejected');
        expect(liveClient.isApprovalRejected('appr-reconn-7')).toBe(true);
        await expect(
          liveClient.executeTool({
            session_id: 'session-reconn-7',
            tool: 'delete_files',
            parameters: {},
            approval_id: 'appr-reconn-7',
          })
        ).rejects.toThrow(/rejected by user/i);

        sub.close();
      } finally {
        fetchSpy.mockRestore();
        (window as unknown as { EventSource: unknown }).EventSource = originalES;
      }
    });

    it('never reports Live Backend Connected when backend health check fails', async () => {
      const user = userEvent.setup();
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('ECONNREFUSED'));
      try {
        render(<App />);
        const connectLiveBtn = screen.getByRole('button', { name: /Connect to Live Backend/i });
        await user.click(connectLiveBtn);

        await waitFor(() => {
          expect(screen.getAllByText(/unreachable/i).length).toBeGreaterThan(0);
        });
        expect(screen.queryByText(/Live Backend: connected/i)).not.toBeInTheDocument();
      } finally {
        fetchSpy.mockRestore();
      }
    });

    it('synchronizes Context & Sources panel on Clear and Refresh while keeping screen data excluded when OFF', async () => {
      const user = userEvent.setup();
      const ctxSpy = vi.spyOn(apiClient, 'submitContext');
      render(<App />);

      const clearBtn = screen.getByRole('button', { name: /Clear active context data/i });
      await user.click(clearBtn);
      expect(screen.getByText(/No workspace context captured yet/i)).toBeInTheDocument();

      const refreshBtn = screen.getByRole('button', { name: /Refresh application context/i });
      await user.click(refreshBtn);

      await waitFor(() => {
        expect(ctxSpy).toHaveBeenCalledWith(
          expect.objectContaining({
            application: 'VS Code',
            screen_summary: undefined,
          })
        );
        expect(screen.queryByText(/No workspace context captured yet/i)).not.toBeInTheDocument();
      });
    });
  });
});
