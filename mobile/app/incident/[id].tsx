import { useCallback, useState } from "react";
import { Link, router, useLocalSearchParams } from "expo-router";
import { Text, View } from "react-native";
import { Page, PageHeader, card, Badge, Notice, Button, Loading } from "@/components/ui";
import { colors, textStyles } from "@/components/theme";
import { DriftDetails } from "@/components/drift-details";
import { api } from "@/lib/api";
import { copyText } from "@/lib/copy-text";
import { allPages, formatDateTime, messageFrom } from "@/lib/monitoring";
import { useFocusData } from "@/lib/use-focus-data";

export default function IncidentDetail() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { data, error, loading, refresh } = useFocusData(
    useCallback(
      async (signal: AbortSignal) => {
        const [incident, deliveries, channels] = await Promise.all([
          api.incidents.get(id, signal),
          allPages((cursor) => api.incidents.deliveries(id, cursor, signal)),
          allPages((cursor) => api.channels.list(cursor, signal)),
        ]);
        const run = await api.checks.get(incident.last_failed_check_run_id, signal);
        return { incident, deliveries, channels, run };
      },
      [id],
    ),
  );
  const [busy, setBusy] = useState(false),
    [feedback, setFeedback] = useState("");
  const [manualCopy, setManualCopy] = useState("");
  const [issueUrl, setIssueUrl] = useState<string>();
  async function act(fn: () => Promise<string>) {
    setBusy(true);
    setFeedback("");
    try {
      setFeedback(await fn());
    } catch (e) {
      setFeedback(messageFrom(e));
    } finally {
      setBusy(false);
    }
  }
  async function copy(value: string) {
    setManualCopy("");
    if (!(await copyText(value))) {
      setManualCopy(value);
      return "Clipboard access unavailable. Select the text below to copy it manually.";
    }
    return "Copied to clipboard.";
  }
  const incident = data?.incident;
  return (
    <Page narrow>
      <Button
        label="Incidents"
        icon="arrow-left"
        variant="quiet"
        onPress={() => router.navigate("/incidents")}
      />
      <PageHeader title="Incident detail" description={incident?.endpoint_url} />
      {error && <Notice message={error} error retry={refresh} />}
      {loading && !data && <Loading label="Loading incident" />}
      {incident && data && (
        <>
          <View style={card.panel}>
            <View style={card.between}>
              <Text style={textStyles.heading}>Contract diff</Text>
              <Badge label={incident.status} />
            </View>
            <DriftDetails run={data.run} />
          </View>
          <View style={card.panel}>
            <Text style={textStyles.heading}>AI Incident Commander</Text>
            <View style={card.row}>
              {incident.severity && (
                <Badge label={incident.severity} tone={incident.severity === "P1" ? "danger" : "warning"} />
              )}
              {incident.triage_provider && (
                <Badge
                  label={incident.triage_provider[0].toUpperCase() + incident.triage_provider.slice(1)}
                />
              )}
            </View>
            <Text style={textStyles.body}>{incident.ai_summary ?? "Awaiting triage."}</Text>
            {incident.client_impact && (
              <>
                <Text style={textStyles.label}>Client impact</Text>
                <Text style={textStyles.muted}>{incident.client_impact}</Text>
              </>
            )}
            {(
              [
                ["curl", incident.repro_curl],
                ["pytest", incident.repro_pytest],
              ] as const
            ).map(
              ([lang, code]) =>
                code && (
                  <View
                    key={lang}
                    style={{ padding: 14, gap: 9, backgroundColor: colors.input, borderRadius: 8 }}
                  >
                    <View style={card.between}>
                      <Text style={textStyles.label}>{lang}</Text>
                      <Button
                        label="Copy"
                        icon="copy"
                        disabled={busy}
                        onPress={() => void act(() => copy(code))}
                      />
                    </View>
                    <Text selectable style={textStyles.code}>
                      {code
                        .split(/("(?:[^"\\]|\\.)*"|'[^']*'|\b(?:import|from|def|assert|curl)\b)/g)
                        .map((token, i) => (
                          <Text
                            key={i}
                            style={{
                              color:
                                i % 2 ? (/^["']/.test(token) ? colors.success : colors.brand) : colors.text,
                            }}
                          >
                            {token}
                          </Text>
                        ))}
                    </Text>
                  </View>
                ),
            )}
            <View style={card.row}>
              <Button
                label="Re-run AI Triage"
                disabled={busy}
                onPress={() =>
                  void act(async () => {
                    await api.incidents.diagnose(id);
                    refresh();
                    return "Triage updated.";
                  })
                }
              />
              <Button
                label="Copy Codex Repair Brief"
                disabled={busy || !incident.codex_repair_prompt}
                onPress={() =>
                  void act(() =>
                    copy(
                      incident.codex_repair_prompt +
                        "\n\nUse the pulseguard MCP get_incident_contract_diff tool for incident " +
                        id +
                        " and follow the incident-triage skill.",
                    ),
                  )
                }
              />
              <Button
                label="Export GitHub Issue"
                disabled={busy}
                onPress={() =>
                  void act(async () => {
                    const issue = await api.incidents.issue(id);
                    setIssueUrl(issue.url);
                    return "GitHub issue draft ready.";
                  })
                }
              />
              {incident.status === "open" && (
                <Button
                  label="Mark Resolved"
                  disabled={busy}
                  onPress={() =>
                    void act(async () => {
                      await api.incidents.resolve(id);
                      refresh();
                      return "Incident resolved.";
                    })
                  }
                />
              )}
            </View>
            {!!feedback && <Notice message={feedback} />}
            {!!manualCopy && <Text selectable style={textStyles.code}>{manualCopy}</Text>}
            {issueUrl && (
              <Link href={issueUrl as `https://${string}`} target="_blank" rel="noopener noreferrer" style={{ color: colors.brand }}>
                Open GitHub issue draft
              </Link>
            )}
          </View>
          <View style={card.panel}>
            <Text style={textStyles.heading}>Alert delivery log</Text>
            {!data.deliveries.length && <Text style={textStyles.muted}>No deliveries recorded.</Text>}
            {data.deliveries.map((d) => (
              <View key={d.id}>
                <Text style={textStyles.code}>
                  {[
                    data.channels.find((c) => c.id === d.channel_id)?.channel_type ?? "Channel",
                    d.http_status,
                    d.status,
                    d.latency_ms + " ms",
                    d.error_message,
                  ]
                    .filter((v) => v != null)
                    .join(" · ")}
                </Text>
                <Text style={textStyles.small}>{formatDateTime(d.created_at)}</Text>
              </View>
            ))}
          </View>
        </>
      )}
    </Page>
  );
}
