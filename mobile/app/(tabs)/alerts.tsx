import { useState } from "react";
import { Link } from "expo-router";
import { Text, View, Switch } from "react-native";
import { Page, PageHeader, Button, Field, Notice, card } from "@/components/ui";
import { colors, textStyles } from "@/components/theme";
import { api, type Account, type ChannelType } from "@/lib/api";
import { allPages, messageFrom } from "@/lib/monitoring";
import { useFocusData } from "@/lib/use-focus-data";

async function load(signal: AbortSignal) {
  const [account, channels] = await Promise.all([
    api.auth.me(signal),
    allPages((cursor) => api.channels.list(cursor, signal)),
  ]);
  return { account, channels };
}
function StatusSettings({ account, saved }: { account: Account; saved: () => void }) {
  const [slug, setSlug] = useState(account.public_slug ?? "");
  const [visible, setVisible] = useState(account.is_status_public);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  async function save() {
    setBusy(true);
    try {
      await api.auth.settings({ public_slug: slug.trim(), is_status_public: visible });
      saved();
      setMessage("Settings saved.");
    } catch (e) {
      setMessage(messageFrom(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <View style={card.panel}>
      <Text style={textStyles.heading}>Public status page</Text>
      <View style={card.between}>
        <Text style={textStyles.label}>Publish service health</Text>
        <Switch accessibilityLabel="Publish service health" value={visible} onValueChange={setVisible} />
      </View>
      <Field
        label="Status page slug"
        value={slug}
        autoCapitalize="none"
        onChangeText={setSlug}
        placeholder="team-status"
      />
      <Button label="Save settings" disabled={!slug.trim()} pending={busy} onPress={() => void save()} />
      {!!message && <Notice message={message} />}
      {account.public_slug && account.is_status_public && (
        <Link
          style={{ color: colors.brand }}
          href={{ pathname: "/status/[slug]", params: { slug: account.public_slug } }}
        >
          /status/{account.public_slug}
        </Link>
      )}
    </View>
  );
}
export default function Alerts() {
  const { data, error, refresh } = useFocusData(load);
  const [type, setType] = useState<ChannelType>("discord");
  const [name, setName] = useState(""),
    [target, setTarget] = useState(""),
    [chat, setChat] = useState("");
  const [busy, setBusy] = useState(false),
    [feedback, setFeedback] = useState("");
  async function act(fn: () => Promise<string>) {
    setBusy(true);
    setFeedback("");
    try {
      setFeedback(await fn());
      refresh();
    } catch (e) {
      setFeedback(messageFrom(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Page narrow>
      <PageHeader
        title="Alerts & status"
        description="Route incident notifications and publish service health."
      />
      {error && <Notice error message={error} retry={refresh} />}
      <View style={card.panel}>
        <Text style={textStyles.heading}>Notification channels</Text>
        <View style={card.row}>
          {(["discord", "slack", "telegram", "webhook"] as const).map((t) => (
            <Button
              key={t}
              label={t[0].toUpperCase() + t.slice(1)}
              variant={t === type ? "primary" : "secondary"}
              onPress={() => {
                setType(t);
                setTarget("");
              }}
            />
          ))}
        </View>
        <Field label="Channel name" value={name} onChangeText={setName} />
        <Field
          label={type === "telegram" ? "Bot token" : "Webhook URL"}
          secureTextEntry
          autoCapitalize="none"
          value={target}
          onChangeText={setTarget}
        />
        {type === "telegram" && <Field label="Telegram chat ID" value={chat} onChangeText={setChat} />}
        <Button
          label="Add channel"
          disabled={busy || !name.trim() || !target.trim() || (type === "telegram" && !chat.trim())}
          onPress={() =>
            void act(async () => {
              await api.channels.create({
                channel_type: type,
                name: name.trim(),
                target_url_or_token: target.trim(),
                ...(type === "telegram" ? { telegram_chat_id: chat.trim() } : {}),
              });
              setName("");
              setTarget("");
              setChat("");
              return "Channel added.";
            })
          }
        />
      </View>
      {!!feedback && <Notice message={feedback} />}
      {data?.channels
        .filter((c) => c.is_active)
        .map((c) => (
          <View key={c.id} style={card.panel}>
            <Text style={textStyles.heading}>{c.name}</Text>
            <Text style={textStyles.small}>{c.channel_type}</Text>
            <View style={card.row}>
              <Button
                label="Send Test Alert"
                disabled={busy}
                onPress={() =>
                  void act(async () => {
                    const d = await api.channels.test(c.id);
                    return [c.name, d.status, d.http_status, d.latency_ms + " ms", d.error_message]
                      .filter((v) => v != null)
                      .join(" · ");
                  })
                }
              />
              <Button
                label="Remove"
                variant="danger"
                disabled={busy}
                onPress={() =>
                  void act(async () => {
                    await api.channels.remove(c.id);
                    return "Channel removed.";
                  })
                }
              />
            </View>
          </View>
        ))}
      {data && <StatusSettings account={data.account} saved={refresh} />}
    </Page>
  );
}
