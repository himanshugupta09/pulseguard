import { router } from "expo-router";
import { useCallback, useState } from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";
import { DriftDetails } from "@/components/drift-details";
import { Badge, Button, card, EmptyState, Loading, Notice, Page, PageHeader } from "@/components/ui";
import { colors, textStyles } from "@/components/theme";
import { api, type IncidentStatus } from "@/lib/api";
import { allPages, formatDateTime, inBatches, messageFrom } from "@/lib/monitoring";
import { useFocusData } from "@/lib/use-focus-data";

const filters = [{ key: "open", label: "Open" }, { key: "resolved", label: "Resolved" }, { key:"all", label:"All" }] as const;

export default function Incidents() {
  const [status, setStatus] = useState<IncidentStatus | "all">("open");
  const [resolving, setResolving] = useState<string>();
  const [actionError, setActionError] = useState<string>();

  const load = useCallback(async (signal: AbortSignal) => {
    const [incidents, endpoints] = await Promise.all([
      allPages((cursor) => api.incidents.list({ status:status==="all"?undefined:status, cursor, limit: 100 }, signal)),
      allPages((cursor) => api.endpoints.list({ cursor, limit: 100 }, signal)),
    ]);
    const runs = await inBatches(incidents, (incident) => api.checks.get(incident.last_failed_check_run_id, signal));
    return {
      incidents,
      endpoints: new Map(endpoints.map((endpoint) => [endpoint.id, endpoint])),
      runs: new Map(runs.map((run) => [run.id, run])),
    };
  }, [status]);

  const { data, error, loading, refresh } = useFocusData(load);

  async function resolve(id: string) {
    if (resolving) return;
    setResolving(id);
    setActionError(undefined);
    try {
      await api.incidents.resolve(id);
      refresh();
    } catch (cause) {
      setActionError(messageFrom(cause));
    } finally {
      setResolving(undefined);
    }
  }

  return (
    <Page>
      <PageHeader title="Incidents" description="Review failing probes and resolve incidents."
        action={<Button label="Refresh" icon="refresh-cw" variant="quiet" onPress={refresh} pending={loading && !!data} />} />
      <View accessibilityRole="tablist" style={styles.filters}>
        {filters.map((filter) => (
          <Pressable key={filter.key} accessibilityRole="tab" accessibilityState={{ selected: status === filter.key }}
            onPress={() => { setStatus(filter.key); setActionError(undefined); }}
            style={[styles.filter, status === filter.key && styles.filterActive]}>
            <Text style={[textStyles.label, status === filter.key && styles.filterActiveText]}>{filter.label}</Text>
          </Pressable>
        ))}
      </View>
      {error && <Notice message={error} error retry={refresh} />}
      {actionError && <Notice message={actionError} error />}
      {!data && loading && <Loading label="Loading incidents…" />}
      {data?.incidents.length === 0 && <EmptyState icon={status === "open" ? "check-circle" : "archive"}
        title={status === "open" ? "No open incidents" : status==="all"?"No incidents":"No resolved incidents"}
        description={status === "open" ? "Failing checks will appear here." : status==="all"?"Incidents will appear after a failed check.":"Closed incidents will appear here."} />}
      {data?.incidents.map((incident) => {
        const endpoint = data.endpoints.get(incident.endpoint_id);
        const run = data.runs.get(incident.last_failed_check_run_id);
        return (
          <View key={incident.id} style={card.panel}>
            <View style={card.between}>
              <Text accessibilityRole="header" style={[textStyles.heading, styles.monitorName]}>{endpoint?.name ?? "Archived monitor"}</Text>
              <Badge label={incident.status === "open" ? "Open" : "Resolved"} tone={incident.status === "open" ? "warning" : "success"} />
            </View>
            <View style={card.row}>{incident.severity && <Badge label={incident.severity} tone={incident.severity==="P1"?"danger":"warning"}/>}
              {incident.triage_provider && <Badge label={incident.triage_provider[0].toUpperCase()+incident.triage_provider.slice(1)}/>}
              <Button label="Incident Commander" icon="arrow-up-right" onPress={()=>router.push({pathname:"/incident/[id]",params:{id:incident.id}})}/></View>
            {endpoint && <Text selectable numberOfLines={2} style={textStyles.code}>{endpoint.url}</Text>}
            <View style={styles.meta}>
              <Text style={textStyles.small}>Opened {formatDateTime(incident.opened_at)}</Text>
              {incident.resolved_at && <Text style={textStyles.small}>Resolved {formatDateTime(incident.resolved_at)}</Text>}
            </View>
            {run && <View style={styles.drift}>
              <Text style={textStyles.label}>Last failed check</Text>
              <DriftDetails run={run} />
            </View>}
            <View style={card.row}>
              {endpoint && <Button label="Monitor Details" icon="arrow-up-right" variant="quiet" onPress={() => {
                router.push({ pathname: "/endpoint/[id]", params: { id: endpoint.id } });
              }} />}
              {incident.status === "open" && <Button label={resolving === incident.id ? "Resolving…" : "Mark Resolved"}
                icon="check" disabled={!!resolving && resolving !== incident.id} pending={resolving === incident.id}
                onPress={() => void resolve(incident.id)} />}
            </View>
          </View>
        );
      })}
    </Page>
  );
}

const styles = StyleSheet.create({
  filters: { flexDirection: "row", gap: 4, backgroundColor: colors.surface, alignSelf: "flex-start", borderColor: colors.border, borderWidth: 1, borderRadius: 10, padding: 4 },
  filter: { minHeight: 37, minWidth: 82, paddingHorizontal: 13, justifyContent: "center", alignItems: "center", borderRadius: 6 },
  filterActive: { backgroundColor: colors.brandTint },
  filterActiveText: { color: colors.brand },
  monitorName: { flexShrink: 1 },
  meta: { flexDirection: "row", flexWrap: "wrap", gap: 12 },
  drift: { gap: 8 },
});
