import { useCallback } from "react";
import { useLocalSearchParams } from "expo-router";
import { Text, View } from "react-native";
import { Page, PageHeader, card, Badge, Notice, Loading } from "@/components/ui";
import { textStyles } from "@/components/theme";
import { UptimeStrip } from "@/components/telemetry";
import { api } from "@/lib/api";
import { useFocusData } from "@/lib/use-focus-data";

export default function PublicStatus() {
  const { slug } = useLocalSearchParams<{ slug: string }>();
  const { data, error, refresh, loading } = useFocusData(
    useCallback((signal: AbortSignal) => api.publicStatus(slug, signal), [slug]),
  );
  return (
    <Page narrow>
      <PageHeader title="System status" description={slug} />
      {error && <Notice error message={error} retry={refresh} />}
      {loading && !data && <Loading label="Loading service health" />}
      {data && (
        <>
          <View style={card.panel}>
            <Badge
              tone={
                data.overall_status === "operational"
                  ? "success"
                  : data.overall_status === "degraded"
                    ? "danger"
                    : "neutral"
              }
              label={data.overall_status}
            />
            <Text style={textStyles.title}>
              {data.overall_status === "unknown"
                ? "Awaiting checks"
                : data.overall_status === "operational"
                  ? "All Systems Operational"
                  : "Contract Drift Detected"}
            </Text>
            <Text style={textStyles.code}>Overall uptime · {data.uptime_percentage ?? "—"}%</Text>
          </View>
          {data.endpoints.map((e, i) => (
            <View style={card.panel} key={i}>
              <View style={card.between}>
                <Text style={textStyles.heading}>{e.name}</Text>
                <Text style={textStyles.code}>{e.uptime_percentage ?? "—"}% uptime</Text>
              </View>
              <UptimeStrip results={e.latency_bars.map((b) => b.passed)} />
              <Text style={textStyles.small}>{e.status} · Last 24 checks</Text>
            </View>
          ))}
        </>
      )}
    </Page>
  );
}
