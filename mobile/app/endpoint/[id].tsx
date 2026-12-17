import { router, useLocalSearchParams } from "expo-router";
import { useCallback, useState } from "react";
import { StyleSheet, Text, useWindowDimensions, View } from "react-native";
import { DriftDetails } from "@/components/drift-details";
import { Badge, Button, card, EmptyState, Loading, Notice, Page, PageHeader } from "@/components/ui";
import { colors, textStyles } from "@/components/theme";
import { api, type CheckRun } from "@/lib/api";
import { LatencyChart } from "@/components/telemetry";
import { checkStatus, formatDateTime, messageFrom, monitorStatus } from "@/lib/monitoring";
import { useFocusData } from "@/lib/use-focus-data";

type OlderChecks = { anchor: string; items: CheckRun[]; next: string | null };

export default function EndpointRoute() {
  const { id } = useLocalSearchParams<{ id: string }>();
  if (!id) return <Page><Notice message="A monitor ID is required." error /></Page>;
  return <EndpointDetails key={id} id={id} />;
}

function EndpointDetails({ id }: { id: string }) {
  const desktop = useWindowDimensions().width >= 760;
  const load = useCallback(async (signal: AbortSignal) => {
    const [endpoint, history] = await Promise.all([
      api.endpoints.get(id, signal),
      api.endpoints.checks(id, { limit: 20 }, signal),
    ]);
    return { endpoint, history };
  }, [id]);
  const { data, error, loading, refresh } = useFocusData(load);
  const [actionError, setActionError] = useState<string>();
  const [working, setWorking] = useState<"check" | "delete" | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [paging, setPaging] = useState(false);
  const [older, setOlder] = useState<OlderChecks>();
  const anchor = data?.history.next_cursor;
  const matchingOlder = older?.anchor === anchor ? older : undefined;
  const next = matchingOlder ? matchingOlder.next : anchor;

  async function runCheck() {
    if (working) return;
    setWorking("check");
    setActionError(undefined);
    try {
      await api.endpoints.check(id);
      refresh();
    } catch (cause) {
      setActionError(messageFrom(cause));
    } finally {
      setWorking(null);
    }
  }

  async function remove() {
    if (working) return;
    setWorking("delete");
    setActionError(undefined);
    try {
      await api.endpoints.remove(id);
      router.replace("/");
    } catch (cause) {
      setActionError(messageFrom(cause));
    } finally {
      setWorking(null);
    }
  }

  async function loadOlder() {
    if (!anchor || !next || paging) return;
    setPaging(true);
    setActionError(undefined);
    try {
      const page = await api.endpoints.checks(id, { limit: 20, cursor: next });
      setOlder((previous) => ({
        anchor,
        next: page.next_cursor,
        items: [...(previous?.anchor === anchor ? previous.items : []), ...page.items],
      }));
    } catch (cause) {
      setActionError(messageFrom(cause));
    } finally {
      setPaging(false);
    }
  }

  const latest = data?.history.items[0];
  const runs = [...(data?.history.items ?? []), ...(matchingOlder?.items ?? [])];

  return (
    <Page>
      <Button label="All Monitors" icon="arrow-left" variant="quiet" onPress={() => router.replace("/")} />
      {error && <Notice message={error} error retry={refresh} />}
      {actionError && <Notice message={actionError} error />}
      {!data && loading && <Loading label="Loading monitor…" />}
      {data && <>
        <PageHeader title={data.endpoint.name}
          action={<Button label={working === "check" ? "Checking…" : "Run Probe"} icon="play" variant="primary"
            disabled={!data.endpoint.enabled || working === "delete"} pending={working === "check"} onPress={() => void runCheck()} />} />
        <View style={card.panel}>
          <View style={card.between}>
            <Text selectable style={[textStyles.code, styles.url]}>GET {data.endpoint.url}</Text>
            <Badge {...monitorStatus(data.endpoint, latest)} />
          </View>
          <View style={styles.metrics}>
            <Metric label="Last latency" value={latest ? `${latest.duration_ms} ms` : "—"} />
            <Metric label="HTTP response" value={latest?.observed_status?.toString() ?? "—"} />
            <Metric label="Expected HTTP status" value={String(data.endpoint.expected_status)} />
          </View>
        </View>
        <View style={card.between}>
          <Text accessibilityRole="header" style={textStyles.heading}>Check history</Text>

          <Button label="Refresh" icon="refresh-cw" variant="quiet" pending={loading} onPress={refresh} />
        </View>
        {!!runs.length && <View style={card.panel}>
          <Text style={textStyles.label}>Response latency · latest {Math.min(runs.length,20)} checks</Text>
          <LatencyChart samples={runs.slice(0,20).map(r=>r.duration_ms).reverse()} />
        </View>}
        {runs.length === 0 && <EmptyState icon="clock" title="No checks yet" description="Run a check to see its latency and contract results." />}
        <View style={styles.timeline}>
          {desktop && runs.length > 0 ? <View style={card.panel}><HistoryRow cells={["Finished","Trigger","HTTP","Latency","Outcome"]}/>{runs.map(run=><HistoryRow key={run.id} cells={[formatDateTime(run.finished_at),run.trigger,String(run.observed_status ?? "—"),run.duration_ms+" ms",run.outcome.replaceAll("_"," ")]} />)}</View> : runs.map((run, index) => <TimelineItem key={run.id} run={run} latest={index === 0} />)}
          {next && <Button label="Load Older Checks" icon="chevron-down" pending={paging} onPress={() => void loadOlder()} />}
        </View>
        <View style={card.panel}><Text style={textStyles.heading}>Expected contract</Text>
          <Text selectable style={textStyles.code}>{data.endpoint.body_contract ? JSON.stringify(data.endpoint.body_contract,null,2) : "Status-only check"}</Text>
        </View>
        <View style={styles.manage}>
          {confirming ? (
            <View style={card.panel} accessibilityLiveRegion="polite">
              <Text accessibilityRole="header" style={textStyles.heading}>Delete this monitor?</Text>
              <Text style={textStyles.muted}>PulseGuard will stop checking this endpoint and keep its recorded history.</Text>
              <View style={card.row}>
                <Button label="Cancel" disabled={working === "delete"} onPress={() => setConfirming(false)} />
                <Button label="Delete Monitor" icon="trash-2" variant="danger" pending={working === "delete"}
                  disabled={working === "check"} onPress={() => void remove()} />
              </View>
            </View>
          ) : <Button label="Delete Monitor" icon="trash-2" variant="danger" disabled={!!working} onPress={() => setConfirming(true)} />}
        </View>
      </>}
    </Page>
  );
}

function HistoryRow({cells}:{cells:string[]}) {
  return <View style={{flexDirection:"row",gap:12,paddingVertical:8,borderBottomWidth:1,borderColor:colors.border}}>{cells.map((cell,i)=><Text key={i} style={[textStyles.code,{flex:i===0?2:1}]}>{cell}</Text>)}</View>;
}

function Metric({ label, value }: { label: string; value: string }) {
  return <View style={styles.metric}><Text style={textStyles.small}>{label}</Text><Text style={styles.metricValue}>{value}</Text></View>;
}

function TimelineItem({ run, latest }: { run: CheckRun; latest: boolean }) {
  const [expanded, setExpanded] = useState(latest && run.outcome !== "passed");
  const status = checkStatus(run);
  return (
    <View style={styles.timelineItem}>
      <View style={[styles.timelineDot, run.outcome === "passed" ? styles.dotHealthy : styles.dotAlert]} />
      <View style={[card.panel, styles.timelineCard]}>
        <View style={card.between}>
          <Text style={textStyles.label}>{formatDateTime(run.finished_at)}</Text>
          <Badge {...status} />
        </View>
        <View style={styles.historyMetrics}>
          <Text style={textStyles.code}>{run.observed_status != null ? `HTTP ${run.observed_status}` : "No HTTP response"}</Text>
          <Text style={textStyles.code}>{run.duration_ms} ms</Text>
          <Text style={textStyles.small}>{run.trigger === "manual" ? "Manual" : "Scheduled"}</Text>
        </View>
        {run.outcome !== "passed" && <Button
          label={expanded ? "Hide Check Details" : "View Check Details"} icon={expanded ? "chevron-up" : "chevron-down"}
          variant="quiet" onPress={() => setExpanded(!expanded)} />}
        {expanded && <DriftDetails run={run} />}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  url: { flexShrink: 1, minWidth: 0, maxWidth: "100%" },
  metrics: { flexDirection: "row", flexWrap: "wrap", gap: 10 },
  metric: { backgroundColor: colors.input, padding: 12, borderRadius: 9, flexBasis: 145, flexGrow: 1, gap: 4 },
  metricValue: { fontFamily: "monospace", color: colors.text, fontSize: 19, fontWeight: "700", fontVariant: ["tabular-nums"] },
  timeline: { gap: 12 },
  timelineItem: { flexDirection: "row", gap: 12, alignItems: "flex-start" },
  timelineCard: { flex: 1, gap: 10 },
  timelineDot: { width: 9, height: 9, borderRadius: 5, marginTop: 20, marginLeft: 3 },
  dotHealthy: { backgroundColor: colors.success },
  dotAlert: { backgroundColor: colors.warning },
  historyMetrics: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 14 },
  manage: { marginTop: 7, borderTopWidth: 1, borderTopColor: colors.border, paddingTop: 18 },
});
