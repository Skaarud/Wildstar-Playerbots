# Install the pinned upstream builds privately inside this server directory.
install_toolchain() {
  local rt="$root/runtime"
  mkdir -p "$rt"
  (
    cd "$rt"
    if [[ ! -x otp/bin/erl || ! -f otp-installed ]]; then
      curl -fLSs --retry 3 https://builds.hex.pm/builds/otp/ubuntu-24.04/OTP-28.5.0.7.tar.gz -o otp.tar.gz
      echo '90f1dfa231e1536069e445e0d212a8b8fb57f2e8601c55062f500b2a42699a3d  otp.tar.gz' | sha256sum -c -
      mkdir -p otp
      tar xzf otp.tar.gz -C otp --strip-components=1
      (cd otp && ./Install -minimal "$PWD")
      touch otp-installed
    fi
    if [[ ! -x elixir/bin/mix ]]; then
      curl -fLSs --retry 3 https://builds.hex.pm/builds/elixir/v1.19.6-otp-28.zip -o elixir.zip
      echo 'd69db87541e1e5f4fa3f803353c01a30d4ef0e236c6bf53128b2bbed8b0b9b7e  elixir.zip' | sha256sum -c -
      unzip -qo elixir.zip -d elixir
    fi
  )
  export PATH="$rt/otp/bin:$rt/elixir/bin:$PATH"
  export MIX_HOME="$rt/mix" HEX_HOME="$rt/hex"
  export ERL_FLAGS="${ERL_FLAGS:-+S 4}"
  elixir --version
}
