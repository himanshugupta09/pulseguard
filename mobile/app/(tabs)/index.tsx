import { UptimeStrip } from "@/components/telemetry";
import Feather from "@expo/vector-icons/Feather";
import { router } from "expo-router";
import { useState } from "react";
import { StyleSheet, Text, useWindowDimensions, View } from "react-native";
import { Badge, Button, card, EmptyState, Loading, Notice, Page, PageHeader } from "@/components/ui";
import { colors, textStyles } from "@/components/theme";
import { api, type ChaosMode, type Endpoint } from "@/lib/api";
import { allPages, formatDateTime, inBatches, messageFrom, monitorStatus } from "@/lib/monitoring";
import { useFocusData } from "@/lib/use-focus-data";

async function loadDashboard(signal: AbortSignal) {
  const [endpoints, incidents, chaos] = await Promise.all([
    allPages((cursor) => api.endpoints.list({ cursor, limit: 100 }, signal)),
    allPages((cursor) => api.incidents.list({ cursor, limit: 100, status: "open" }, signal)),
    api.chaosConfig(signal),
  ]);
  const latest = await inBatches(endpoints, async ({ id }) => {
    const { items } = await api.endpoints.checks(id, { limit: 24 }, signal);
    return { id, items };
  });
  return {
    endpoints,
    checkoutUrl: chaos.checkout_url,
    openIncidents: incidents.length,
    latest: Object.fromEntries(latest.map(({ id, items }) => [id, items] as const)),
  };
}

export default function Dashboard() {
  const wide = useWindowDimensions().width >= 780;
  const { data, error, loading, refresh } = useFocusData(loadDashboard);
  const [pending, setPending] = useState<Set<string>>(() => new Set());
  const [actionError, setActionError] = useState<string>();

  async function runCheck(endpoint: Endpoint) {
    if (pending.has(endpoint.id)) return;
    setActionError(undefined);
    setPending((previous) => new Set(previous).add(endpoint.id));
    try {
      await api.endpoints.check(endpoint.id);
      refresh();
    } catch (cause) {
      setActionError(`${endpoint.name}: ${messageFrom(cause)}`);
    } finally {
      setPending((previous) => {
        const next = new Set(previous);
        next.delete(endpoint.id);
        return next;
      });
    }
  }

  const all = Object.values(data?.latest ?? {}).flat();
  const lab = data?.endpoints.find((endpoint) => endpoint.url === data.checkoutUrl);
  const [busy, setBusy] = useState<ChaosMode>();
  const [report, setReport] = useState("");
  async function simulate(mode: ChaosMode) {
    if (!data || busy) return;
    setBusy(mode);
    setActionError(undefined);
    setReport("");
    try {
      let checkout = lab;
      if (!checkout) {
        const url = data.checkoutUrl;
        await api.chaos("healthy");
        const { expected_status, body_contract } = await api.endpoints.infer(url);
        checkout = await api.endpoints.create({
          name: "Chaos Lab checkout",
          url,
          expected_status,
          body_contract,
        });
      }
      await api.chaos(mode);
      const r = await api.endpoints.check(checkout.id);
      setReport(
        [r.outcome.replaceAll("_", " "), "HTTP " + (r.observed_status ?? "—"), r.duration_ms + " ms"].join(
          " · ",
        ),
      );
      refresh();
    } catch (cause) {
      setActionError(messageFrom(cause));
    } finally {
      setBusy(undefined);
    }
  }

  return (
    <Page>
      <PageHeader
        title="Mission Control"
        description="Uptime and latency across the latest 24 checks per monitor."
        action={
          <Button label="Add Monitor" icon="plus" variant="primary" onPress={() => router.navigate("/add")} />
        }
      />
      <View style={styles.summary}>
        <Summary label="Total Monitors" value={data?.endpoints.length} icon="layers" />
        <Summary
          label="Overall uptime"
          value={
            all.length
              ? ((100 * all.filter((r) => r.outcome === "passed").length) / all.length).toFixed(1) + "%"
              : undefined
          }
          icon="check-circle"
          color={colors.success}
        />
        <Summary
          label="Open Incidents"
          value={data?.openIncidents}
          icon="alert-circle"
          color={data?.openIncidents ? colors.danger : colors.muted}
        />
        <Summary
          label="Avg latency (ms)"
          icon="activity"
          value={all.length ? Math.round(all.reduce((n, r) => n + r.duration_ms, 0) / all.length) : undefined}
        />
      </View>
      <View style={[card.panel, { borderLeftColor: colors.brand, borderLeftWidth: 3 }]}>
        <View style={card.between}>
          <Text style={textStyles.heading}>Chaos Lab</Text>
          <Badge label="Interactive sandbox" />
        </View>
        <Text style={textStyles.muted}>
          {lab
            ? "Choose a checkout response and probe its contract."
            : "Choose a mode to create your checkout monitor and run its first probe."}
        </Text>
        <View style={card.row}>
          {(
            [
              ["healthy", "Healthy (200 OK)"],
              ["schema_drift", "Silent Schema Drift (200 OK)"],
              ["latency_spike", "2.5s Latency Spike"],
              ["outage_502", "502 Outage"],
            ] as const
          ).map(([mode, label]) => (
            <View key={mode} style={{ gap: 4 }}>
              <Button
                label={label}
                disabled={!data || lab?.enabled === false || !!busy}
                pending={busy === mode}
                onPress={() => void simulate(mode)}
              />
              {mode === "schema_drift" && <Badge label="Standard uptime monitors miss this" tone="warning" />}
            </View>
          ))}
        </View>
        {!!report && <Text style={textStyles.code}>{report}</Text>}
      </View>
      <View style={styles.sectionHeader}>
        <Text accessibilityRole="header" style={textStyles.heading}>
          Endpoint status
        </Text>
        <Button
          label="Refresh"
          icon="refresh-cw"
          variant="quiet"
          onPress={refresh}
          pending={loading && !!data}
        />
      </View>
      {error && <Notice message={error} error retry={refresh} />}
      {actionError && <Notice message={actionError} error />}
      {!data && loading && <Loading label="Loading monitors…" />}
      {data?.endpoints.length === 0 && (
        <EmptyState
          icon="activity"
          title="No monitors yet"
          description="Add a public API endpoint to start tracking its responses."
          action={
            <Button label="Add your first monitor" icon="plus" onPress={() => router.navigate("/add")} />
          }
        />
      )}
      <View style={styles.grid}>
        {data?.endpoints.map((endpoint) => {
          const history = data.latest[endpoint.id];
          const run = history[0];
          const times = history.map((r) => r.duration_ms).sort((a, b) => a - b);
          const median =
            (times[Math.floor((times.length - 1) / 2)] + times[Math.floor(times.length / 2)]) / 2;
          const status = monitorStatus(endpoint, run);
          const checking = pending.has(endpoint.id);
          const details = () => router.push({ pathname: "/endpoint/[id]", params: { id: endpoint.id } });
          return (
            <View key={endpoint.id} style={[card.panel, styles.monitor, wide && styles.half]}>
              <View style={card.between}>
                <Text accessibilityRole="header" style={[textStyles.heading, styles.monitorName]}>
                  {endpoint.name}
                </Text>
                <Badge {...status} />
              </View>
              <Text selectable numberOfLines={2} style={textStyles.code}>
                GET {endpoint.url}
              </Text>
              <UptimeStrip results={history.map((r) => r.outcome === "passed").reverse()} />
              <View style={styles.metrics}>
                <View style={styles.metric}>
                  <Text style={textStyles.small}>Latest / p50</Text>
                  <Text style={styles.metricValue}>{run ? `${run.duration_ms} / ${median} ms` : "—"}</Text>
                </View>
                <View style={styles.metric}>
                  <Text style={textStyles.small}>Last checked</Text>
                  <Text style={styles.metricValue}>{run ? formatDateTime(run.finished_at) : "Never"}</Text>
                </View>
              </View>
              <View style={card.between}>
                <Button label="Details" icon="arrow-up-right" variant="quiet" onPress={details} />
                <Button
                  label={checking ? "Checking…" : "Run Probe"}
                  icon="play"
                  pending={checking}
                  disabled={!endpoint.enabled}
                  onPress={() => void runCheck(endpoint)}
                />
              </View>
            </View>
          );
        })}
      </View>
    </Page>
  );
}

function Summary({
  label,
  value,
  icon,
  color = colors.brand,
}: {
  label: string;
  value?: number | string;
  icon: "activity" | "layers" | "check-circle" | "alert-circle";
  color?: string;
}) {
  return (
    <View style={styles.summaryItem}>
      <Feather name={icon} size={17} color={color} />
      <Text style={[styles.summaryValue, { color }]}>{value ?? "—"}</Text>
      <Text style={textStyles.small}>{label}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  summary: {
    backgroundColor: colors.surface,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: colors.border,
    flexDirection: "row",
    flexWrap: "wrap",
    padding: 6,
  },
  summaryItem: {
    flexGrow: 1,
    flexBasis: 94,
    minWidth: 88,
    paddingHorizontal: 12,
    paddingVertical: 14,
    gap: 5,
  },
  summaryValue: {
    fontFamily: "monospace",
    fontSize: 31,
    letterSpacing: -1,
    fontWeight: "800",
    fontVariant: ["tabular-nums"],
  },
  sectionHeader: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 10 },
  grid: { flexDirection: "row", flexWrap: "wrap", justifyContent: "space-between", rowGap: 14 },
  monitor: { width: "100%" },
  half: { width: "49.2%" },
  monitorName: { flexShrink: 1 },
  metrics: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 18,
    paddingVertical: 12,
    paddingHorizontal: 13,
    borderRadius: 9,
    backgroundColor: colors.input,
  },
  metric: { flexShrink: 1, gap: 3 },
  metricValue: {
    fontFamily: "monospace",
    color: colors.text,
    fontSize: 13,
    fontWeight: "700",
    fontVariant: ["tabular-nums"],
  },
});
