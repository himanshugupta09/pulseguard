import Feather from "@expo/vector-icons/Feather";
import { router } from "expo-router";
import { useState } from "react";
import { StyleSheet, Text, useWindowDimensions, View } from "react-native";
import { Badge, Button, card, EmptyState, Loading, Notice, Page, PageHeader } from "@/components/ui";
import { colors, textStyles } from "@/components/theme";
import { api, type Endpoint } from "@/lib/api";
import { allPages, formatDateTime, inBatches, messageFrom, monitorStatus } from "@/lib/monitoring";
import { useFocusData } from "@/lib/use-focus-data";

async function loadDashboard(signal: AbortSignal) {
  const [endpoints, incidents] = await Promise.all([
    allPages((cursor) => api.endpoints.list({ cursor, limit: 100 }, signal)),
    allPages((cursor) => api.incidents.list({ cursor, limit: 100, status: "open" }, signal)),
  ]);
  const latest = await inBatches(endpoints, async ({ id }) => {
    const { items } = await api.endpoints.checks(id, { limit: 1 }, signal);
    return { id, run: items.at(0) };
  });
  return { endpoints, openIncidents: incidents.length, latest: Object.fromEntries(latest.map(({ id, run }) => [id, run])) };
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

  const healthy = data?.endpoints.filter((endpoint) => endpoint.enabled && data.latest[endpoint.id]?.outcome === "passed").length;

  return (
    <Page>
      <PageHeader title="Monitors" description="Review endpoint health and run checks on demand."
        action={<Button label="Add Monitor" icon="plus" variant="primary" onPress={() => router.navigate("/add")} />} />
      <View style={styles.summary}>
        <Summary label="Total Monitors" value={data?.endpoints.length} icon="layers" />
        <Summary label="Healthy" value={healthy} icon="check-circle" color={colors.success} />
        <Summary label="Open Incidents" value={data?.openIncidents} icon="alert-circle" color={colors.warning} />
      </View>
      <View style={styles.sectionHeader}>
        <Text accessibilityRole="header" style={textStyles.heading}>Endpoint status</Text>
        <Button label="Refresh" icon="refresh-cw" variant="quiet" onPress={refresh} pending={loading && !!data} />
      </View>
      {error && <Notice message={error} error retry={refresh} />}
      {actionError && <Notice message={actionError} error />}
      {!data && loading && <Loading label="Loading monitors…" />}
      {data?.endpoints.length === 0 && <EmptyState icon="activity" title="No monitors yet"
        description="Add a public API endpoint to start tracking its responses."
        action={<Button label="Add your first monitor" icon="plus" onPress={() => router.navigate("/add")} />} />}
      <View style={styles.grid}>
        {data?.endpoints.map((endpoint) => {
          const run = data.latest[endpoint.id];
          const status = monitorStatus(endpoint, run);
          const checking = pending.has(endpoint.id);
          const details = () => router.push({ pathname: "/endpoint/[id]", params: { id: endpoint.id } });
          return (
            <View key={endpoint.id} style={[card.panel, styles.monitor, wide && styles.half]}>
              <View style={card.between}>
                <Text accessibilityRole="header" style={[textStyles.heading, styles.monitorName]}>{endpoint.name}</Text>
                <Badge {...status} />
              </View>
              <Text selectable numberOfLines={2} style={textStyles.code}>GET {endpoint.url}</Text>
              <View style={styles.metrics}>
                <View style={styles.metric}>
                  <Text style={textStyles.small}>Last latency</Text>
                  <Text style={styles.metricValue}>{run ? `${run.duration_ms} ms` : "—"}</Text>
                </View>
                <View style={styles.metric}>
                  <Text style={textStyles.small}>Last checked</Text>
                  <Text style={styles.metricValue}>{run ? formatDateTime(run.finished_at) : "Never"}</Text>
                </View>
              </View>
              <View style={card.between}>
                <Button label="Details" icon="arrow-up-right" variant="quiet" onPress={details} />
                <Button label={checking ? "Checking…" : "Run Check"} icon="play" pending={checking}
                  disabled={!endpoint.enabled} onPress={() => void runCheck(endpoint)} />
              </View>
            </View>
          );
        })}
      </View>
    </Page>
  );
}

function Summary({ label, value, icon, color = colors.brand }: {
  label: string;
  value?: number;
  icon: "layers" | "check-circle" | "alert-circle";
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
  summary: { backgroundColor: colors.surface, borderRadius: 16, borderWidth: 1, borderColor: colors.border, flexDirection: "row", flexWrap: "wrap", padding: 6 },
  summaryItem: { flexGrow: 1, flexBasis: 94, minWidth: 88, paddingHorizontal: 12, paddingVertical: 14, gap: 5 },
  summaryValue: { fontSize: 31, letterSpacing: -1, fontWeight: "800", fontVariant: ["tabular-nums"] },
  sectionHeader: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 10 },
  grid: { flexDirection: "row", flexWrap: "wrap", justifyContent: "space-between", rowGap: 14 },
  monitor: { width: "100%" },
  half: { width: "49.2%" },
  monitorName: { flexShrink: 1 },
  metrics: { flexDirection: "row", flexWrap: "wrap", gap: 18, paddingVertical: 12, paddingHorizontal: 13, borderRadius: 9, backgroundColor: colors.input },
  metric: { flexShrink: 1, gap: 3 },
  metricValue: { color: colors.text, fontSize: 13, fontWeight: "700", fontVariant: ["tabular-nums"] },
});
