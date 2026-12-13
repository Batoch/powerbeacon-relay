type AgentOsOptions = "linux" | "windows";

const TOKEN_PLACEHOLDER = "<ENROLLMENT_TOKEN>";

const getBackendUrl = () => {
  return import.meta.env.VITE_API_BASE_URL || window.location.origin;
};

const getInstallCommand = (platform: AgentOsOptions, token?: string) => {
  const backendUrl = getBackendUrl();
  const enrollToken = token || TOKEN_PLACEHOLDER;
  if (platform === "linux") {
    return `curl -fsSL ${backendUrl}/install-agent.sh | sudo bash -s -- --backend ${backendUrl} --enroll-token ${enrollToken}`;
  } else {
    return `powershell -ExecutionPolicy Bypass -Command "& { $(irm ${backendUrl}/install-agent.ps1) } -BackendURL '${backendUrl}' -EnrollToken '${enrollToken}'"`;
  }
};

const getManualInstructions = (platform: AgentOsOptions, token?: string) => {
  const backendUrl = getBackendUrl();
  const enrollToken = token || TOKEN_PLACEHOLDER;
  if (platform === "linux") {
    return [
      "# Download the agent binary:",
      `wget ${backendUrl}/agents/linux-amd64 -O powerbeacon-agent`,
      "",
      "# Make it executable:",
      "chmod +x powerbeacon-agent",
      "",
      "# Run the agent (the token is only needed the first time;",
      "# credentials are saved to /var/lib/powerbeacon-agent/state.json):",
      `sudo ./powerbeacon-agent -backend ${backendUrl} -enroll-token ${enrollToken}`,
    ];
  } else {
    return [
      "# Download the agent binary:",
      `Invoke-WebRequest -Uri ${backendUrl}/agents/windows-amd64.exe -OutFile powerbeacon-agent.exe`,
      "",
      "# Run the agent (the token is only needed the first time):",
      `.\\powerbeacon-agent.exe -backend ${backendUrl} -enroll-token ${enrollToken}`,
    ];
  }
};

const getDockerCommand = (token?: string) => {
  const backendUrl = getBackendUrl();
  return [
    "docker run -d --name powerbeacon-agent --restart unless-stopped \\",
    "  --network host \\",
    `  -e BACKEND_URL=${backendUrl} \\`,
    `  -e AGENT_ENROLLMENT_TOKEN=${token || TOKEN_PLACEHOLDER} \\`,
    "  -v powerbeacon-agent:/var/lib/powerbeacon-agent \\",
    "  ghcr.io/batoch/powerbeacon-relay-agent:latest",
  ].join("\n");
};

export { getDockerCommand, getInstallCommand, getManualInstructions };
