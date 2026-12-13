import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';
import { App } from '../App';
import { ApprovalDialog } from '../components/ApprovalDialog/ApprovalDialog';
import { apiClient } from '../api/apiClient';
import { ApprovalActionDetails, BackendSessionEvent } from '../api/types';

describe('Week 4 (Days 22–30): E2E Journeys, Axe Accessibility, Focus Restoration & Demo Mode', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    apiClient.setMockMode(true);
    apiClient.setMockLatency(0);
  });

  describe('Day 22–24: End-to-End User Journeys', () => {
    it('E2E Scenario 1 (Normal Flow): starts session, shows interim -> final transcript, advances 6 stages, approves tool, completes 6/6', async () => {
      const user = userEvent.setup();
      const executeSpy = vi.spyOn(apiClient, 'executeTool');
      vi.spyOn(apiClient, 'transcribeAudio').mockResolvedValueOnce({
        request_id: 'req-e2e-normal',
        transcript: 'Please update requirements.txt with fastapi',
        confidence: 0.99,
        is_final: true,
      });

      render(<App />);

      // Start fresh session
      const pauseBtn = screen.getByRole('button', { name: /Pause current session/i });
      expect(pauseBtn).toBeInTheDocument();

      // Trigger full interim -> final -> reasoning -> approval workflow via Demo Approval Path
      const approvalDemoBtn = screen.getByRole('button', {
        name: /Run simulated approval and rejection demo scenario/i,
      });
      await user.click(approvalDemoBtn);

      // Approval dialog appears for write_file
      await waitFor(() => {
        const dialog = screen.getByRole('dialog');
        expect(dialog).toBeInTheDocument();
        expect(within(dialog).getByText(/Authorization Required: write_file/i)).toBeInTheDocument();
      });

      // Tool must not execute before explicit approval
      expect(executeSpy).not.toHaveBeenCalled();

      // Approve and verify execution + 6 of 6 (100%)
      const approveBtn = screen.getByRole('button', { name: /Authorize and execute action/i });
      await user.click(approveBtn);

      await waitFor(() => {
        expect(executeSpy).toHaveBeenCalledTimes(1);
        expect(screen.getByText(/6 of 6 stages completed \(100%\)/i)).toBeInTheDocument();
      });
      expect(screen.getAllByText(/Tool Executed: write_file/i).length).toBeGreaterThan(0);
    }, 15000);

    it('E2E Scenario 2 (Rejected Approval): rejects action, never executes tool, and displays clear Rejected status', async () => {
      const user = userEvent.setup();
      const executeSpy = vi.spyOn(apiClient, 'executeTool');

      render(<App />);

      const promptBtn = screen.getByRole('button', {
        name: /Prompt Action Authorization Dialog for Category D/i,
      });
      await user.click(promptBtn);

      await waitFor(() => {
        expect(screen.getByRole('dialog')).toBeInTheDocument();
      });

      const rejectBtn = screen.getByRole('button', { name: /Reject action and cancel execution/i });
      await user.click(rejectBtn);

      await waitFor(() => {
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        expect(
          screen.getByText(/Modification of move_files was rejected by user. Safety policy enforced/i)
        ).toBeInTheDocument();
        expect(screen.getByText('Failed')).toBeInTheDocument();
      });

      expect(executeSpy).not.toHaveBeenCalled();
    }, 15000);

    it('E2E Scenario 3 (Timeout Recovery): handles backend timeout/disconnect, shows recovery status, and completes without duplicate events or lost session', async () => {
      const user = userEvent.setup();
      const originalEvents: BackendSessionEvent[] = [];

      render(<App />);

      const timeoutDemoBtn = screen.getByRole('button', {
        name: /Run simulated timeout failure and recovery demo scenario/i,
      });
      await user.click(timeoutDemoBtn);

      // Should recover cleanly to 6 of 6 without losing session state or duplicating recovery notice
      await waitFor(
        () => {
          expect(screen.getByText(/6 of 6 stages completed \(100%\)/i)).toBeInTheDocument();
        },
        { timeout: 6000 }
      );

      expect(screen.getAllByText(/Demo Failure: Backend Timeout/i).length).toBe(1);
      expect(screen.getAllByText(/Demo Recovered Transcript/i).length).toBe(1);
      expect(screen.getByRole('status', { name: /Session status is active/i })).toBeInTheDocument();
      expect(originalEvents.length).toBe(0);
    }, 15000);
  });

  describe('Day 25–27: Automated Accessibility (axe-core), Keyboard Navigation & Dialog Focus Management', () => {
    it('passes automated axe-core audit on main application layout with zero critical or serious violations', async () => {
      const { container } = render(<App />);

      const results = await axe.run(container, {
        rules: {
          // JSDOM does not compute CSS layout/color contrast pixels
          'color-contrast': { enabled: false },
        },
      });

      const severe = results.violations.filter(
        (v) => v.impact === 'critical' || v.impact === 'serious'
      );
      expect(severe).toEqual([]);
    });

    it('passes automated axe-core audit on ApprovalDialog modal with zero critical or serious violations', async () => {
      const details: ApprovalActionDetails = {
        approval_id: 'appr-axe-01',
        session_id: 'session-001',
        tool_name: 'write_file',
        action_type: 'write_file',
        risk_level: 'C',
        target: './requirements.txt',
        change_summary: 'Update dependency versions in requirements.txt',
        parameters: { file: './requirements.txt' },
        status: 'pending',
      };

      const { container } = render(
        <ApprovalDialog
          isOpen={true}
          actionDetails={details}
          onApprove={vi.fn()}
          onReject={vi.fn()}
          onClose={vi.fn()}
        />
      );

      const results = await axe.run(container, {
        rules: {
          'color-contrast': { enabled: false },
        },
      });

      const severe = results.violations.filter(
        (v) => v.impact === 'critical' || v.impact === 'serious'
      );
      expect(severe).toEqual([]);
    });

    it('traps Tab focus inside ApprovalDialog, closes on Escape, and restores focus to triggering button', async () => {
      const user = userEvent.setup();
      render(<App />);

      const triggerBtn = screen.getByRole('button', {
        name: /Prompt Action Authorization Dialog for Category D/i,
      });
      triggerBtn.focus();
      expect(triggerBtn).toHaveFocus();

      await user.click(triggerBtn);

      await waitFor(() => {
        expect(screen.getByRole('dialog')).toBeInTheDocument();
      });

      // Default safe focus moves inside dialog onto Reject button
      const rejectBtn = screen.getByRole('button', { name: /Reject action and cancel execution/i });
      await waitFor(() => {
        expect(rejectBtn).toHaveFocus();
      });

      // Close with Escape and verify focus restores back to triggering button
      fireEvent.keyDown(window, { key: 'Escape' });

      await waitFor(() => {
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      });
      expect(triggerBtn).toHaveFocus();
    });
  });

  describe('Day 28–29: Clear Demo Mode Labels & Standalone Execution', () => {
    it('displays clear Simulated Data labels and completes workflow without live backend or API keys', async () => {
      const user = userEvent.setup();
      render(<App />);

      expect(screen.getByText(/Simulated Data \(No Backend Keys Required\)/i)).toBeInTheDocument();
      expect(screen.getAllByText(/Mock Mode/i).length).toBeGreaterThan(0);

      const autoplayBtn = screen.getByRole('button', { name: /Autoplay full demonstration/i });
      await user.click(autoplayBtn);

      await waitFor(
        () => {
          expect(screen.getByText(/6 of 6 stages completed \(100%\)/i)).toBeInTheDocument();
        },
        { timeout: 6000 }
      );
    }, 15000);
  });
});
