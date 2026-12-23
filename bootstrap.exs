# Run inside apps/bezgelor_db with mix run --no-start.
Application.put_env(:bezgelor_db, :sync_permissions_at_boot, false)
{:ok, _} = Application.ensure_all_started(:bezgelor_db)
Code.eval_file("priv/repo/seeds.exs")
alias BezgelorDb.{Accounts, Authorization, BotTokens}
path = System.fetch_env!("COMPANION_TOKEN_FILE")
realm = BezgelorCore.Realm.id()
owner = path <> ".owner"
case BotTokens.verify(if(File.exists?(path), do: File.read!(path), else: nil), realm) do
  {:ok, row} ->
    File.write!(owner, Accounts.get_by_id(row.account_id).email)
    IO.puts("The local companion token is valid.")
  :error ->
    account =
      if File.exists?(owner) do
        previous = Accounts.get_by_email(File.read!(owner))
        unless previous && Enum.any?(Authorization.get_account_roles(previous), &(&1.name == "Bot User")) do
          raise "Local companion account or Bot User role missing. Check the original database."
        end
        previous
      else
        email = "companion-#{Base.encode16(:crypto.strong_rand_bytes(8))}@example.com"
        {:ok, account} = Accounts.create_account(email, Base.url_encode64(:crypto.strong_rand_bytes(24)))
        {:ok, _} = Authorization.assign_role(account, Authorization.get_role_by_name("Bot User"))
        File.write!(owner, email, [:exclusive])
        account
      end
    {:ok, _, token} = BotTokens.issue(account.id, realm, "Local companion")
    File.write!(path <> ".new", token, [:exclusive])
    File.chmod!(path <> ".new", 0o600)
    File.rename!(path <> ".new", path)
    IO.puts("Local Bot User token stored privately.")
end
