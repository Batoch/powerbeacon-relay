/**
 * Agent installation instructions component.
 *
 * Generates a one-time enrollment token when shown (or a re-enrollment token
 * for `agent`) and embeds it in the install commands.
 */
import { agentsApi } from "@/api/agents";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import type { Agent, EnrollmentToken } from "@/types";
import { AlertCircleIcon, KeyRound, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { CodeBlock } from "../ui/code-block";
import {
  getDockerCommand,
  getInstallCommand,
  getManualInstructions,
} from "./instructions";

interface AgentInstallInstructionsProps {
  /** Re-enroll this agent instead of adding a new one. */
  agent?: Agent | null;
}

export const AgentInstallInstructions = ({
  agent,
}: AgentInstallInstructionsProps) => {
  const agentId = agent?.id;
  const [enrollment, setEnrollment] = useState<EnrollmentToken | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // Bumped by the "New token" button to request another token.
  const [generation, setGeneration] = useState(0);

  useEffect(() => {
    let cancelled = false;
    agentsApi
      .createEnrollmentToken({ agentId })
      .then((created) => {
        if (cancelled) return;
        setEnrollment(created);
        setError(null);
      })
      .catch((err) => {
        if (cancelled) return;
        const apiError = err as {
          response?: { status?: number; data?: { message?: string } };
        };
        setEnrollment(null);
        setError(
          apiError.response?.status === 403
            ? "Only administrators can enroll agents. Ask an administrator for an enrollment token."
            : apiError.response?.data?.message ||
                "Failed to create an enrollment token",
        );
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [agentId, generation]);

  const generateToken = () => {
    setIsLoading(true);
    setGeneration((value) => value + 1);
  };

  const token = enrollment?.token;
  const expiresAt = enrollment
    ? new Date(enrollment.expires_at).toLocaleString()
    : null;

  return (
    <div className="space-y-6">
      <p className="text-base">
        {agent ? (
          <>
            Re-enrolling <span className="font-semibold">{agent.hostname}</span>{" "}
            gives it new credentials while keeping its cluster and devices. Its
            current credentials stop working as soon as the new token is used.
          </>
        ) : (
          <>
            The PowerBeacon agent runs on an always-on machine inside the
            network whose devices you want to power on. It only opens an
            outbound connection to this server: nothing has to be opened or
            forwarded on its network.
          </>
        )}
      </p>

      <div className="bg-muted space-y-3 rounded-md border p-4">
        <div className="flex items-center justify-between gap-4">
          <h3 className="flex items-center gap-2 font-semibold">
            <KeyRound className="h-4 w-4" />
            Enrollment token
          </h3>
          <Button
            variant="outline"
            size="sm"
            onClick={generateToken}
            disabled={isLoading}
          >
            <RefreshCw
              className={`mr-2 h-4 w-4 ${isLoading ? "animate-spin" : ""}`}
            />
            New token
          </Button>
        </div>
        {isLoading && !token && (
          <div className="text-muted-foreground flex items-center gap-2 text-sm">
            <Spinner /> Creating a token…
          </div>
        )}
        {token && (
          <>
            <code className="bg-background block rounded border px-3 py-2 text-sm break-all">
              {token}
            </code>
            <p className="text-muted-foreground text-xs">
              Single use, valid until {expiresAt}. It is shown only once and is
              already included in the commands below.
            </p>
          </>
        )}
        {error && (
          <Alert variant="destructive">
            <AlertCircleIcon />
            <AlertTitle>No enrollment token</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
      </div>

      <div className="space-y-3">
        <h3 className="text-lg font-semibold">Quick Install (Recommended)</h3>
        <CodeBlock
          tabs={[
            {
              code:
                "# Run this command in your terminal:\n" +
                getInstallCommand("linux", token),
              language: "bash",
              label: "Linux",
            },
            {
              code:
                "# Run this command in PowerShell as Administrator:\n" +
                getInstallCommand("windows", token),
              language: "powershell",
              label: "Windows",
            },
            {
              code:
                "# Host networking is required to broadcast magic packets.\n" +
                getDockerCommand(token),
              language: "bash",
              label: "Docker",
            },
          ]}
        />
        <p className="text-muted-foreground text-xs">
          This downloads the agent, enrolls it and starts it as a system
          service.
        </p>
      </div>

      <div className="space-y-3">
        <h3 className="text-lg font-semibold">Manual Installation</h3>
        <CodeBlock
          tabs={[
            {
              code: getManualInstructions("linux", token).join("\n"),
              language: "bash",
              label: "Linux/macOS",
            },
            {
              code: getManualInstructions("windows", token).join("\n"),
              language: "powershell",
              label: "Windows",
            },
          ]}
        />
      </div>

      <Alert>
        <AlertDescription>
          <h4 className="mb-2 font-semibold">📝 Important Notes:</h4>
          <ul className="list-inside list-disc space-y-1 text-sm">
            <li>
              Install the agent on the same network (broadcast domain) as the
              devices it wakes
            </li>
            <li>
              The agent must be able to reach this server over HTTP(S); it keeps
              a WebSocket open to receive commands
            </li>
            <li>
              One agent per network: each network gets its own agent, all
              managed from this page
            </li>
          </ul>
        </AlertDescription>
      </Alert>

      <div className="bg-muted space-y-3 rounded-md border p-4">
        <h4 className="font-semibold">🔍 Verify Installation:</h4>
        <CodeBlock
          tabs={[
            {
              code: `sudo systemctl status powerbeacon-agent\njournalctl -u powerbeacon-agent -f`,
              language: "bash",
              label: "Linux",
            },
            {
              code: `# If installed as service (with NSSM):\nGet-Service PowerBeaconAgent\n# Or if using scheduled task:\nGet-ScheduledTask "PowerBeacon Agent"`,
              language: "powershell",
              label: "Windows",
            },
          ]}
        />
        <p className="text-muted-foreground text-sm">
          The agent appears online on this page as soon as it connects.
        </p>
      </div>

      <Alert variant="default">
        <AlertDescription>
          <h4 className="mb-2 font-semibold">⚠️ Troubleshooting:</h4>
          <ul className="list-inside list-disc space-y-1 text-sm">
            <li>
              &quot;Enrollment token is invalid&quot;: tokens are single use and
              expire; create a new one
            </li>
            <li>
              Behind a reverse proxy, make sure WebSocket upgrades are allowed
              on <code>/api/agents/ws</code>
            </li>
            <li>Check the agent logs for connection errors</li>
          </ul>
        </AlertDescription>
      </Alert>
    </div>
  );
};
