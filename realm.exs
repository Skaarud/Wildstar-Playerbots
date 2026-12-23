# Keep development listeners local and use prebuilt assets.
endpoint = BezgelorPortalWeb.Endpoint
opts = Application.fetch_env!(:bezgelor_portal, endpoint)
Application.put_env(:bezgelor_portal, endpoint, Keyword.merge(opts,
  http: [ip: {127,0,0,1}, port: 4000], watchers: [], code_reloader: false, debug_errors: false))
Application.put_env(:bezgelor_api, :ip, {127,0,0,1})
for app <- [:bezgelor_auth, :bezgelor_realm, :bezgelor_world, :bezgelor_bots,
            :bezgelor_api, :bezgelor_portal] do
  {:ok, _} = Application.ensure_all_started(app, :permanent)
end
IO.puts("Realm started. Local registration http://127.0.0.1:4000/register")
