# Checking what the public sees

{% include-markdown "../README.md" start="<!--public-start-->" end="<!--public-end-->" heading-offset=-1 %}

## Why your own DNS can mislead you

The same hostname can have different answers depending on who is asked:

- **Internal names.** A company or home DNS server can define names that do not exist anywhere else.
- **Overrides.** It can also give a public name a different, internal address.
- **Search domains.** A machine may retry a name it cannot find with a suffix such as `.corp.example.com`. If that suffix
  has a wildcard record, every dead domain appears to exist. This plugin never does that for names containing a dot,
  with or without `public_only`.
- **Interception.** A router can answer DNS queries itself, even those addressed to a public server.

```mermaid
flowchart LR
    plugin["polars-urlcheck"]
    plugin -->|"default"| system["Your machine's<br/>DNS settings"] --> router["Home or company<br/>DNS"]
    plugin -->|"dns_servers=['1.1.1.1']<br/>port 53, unencrypted"| intercept{"Intercepted?"}
    intercept -->|yes| router
    intercept -->|no| public["Public DNS"]
    plugin -->|"public_only=True<br/>HTTPS, certificate checked"| public
```

## Choosing a mode

| You want to know                                   | Use                                                             |
| -------------------------------------------------- | --------------------------------------------------------------- |
| Does this link work from here?                     | The defaults                                                    |
| Does this link work for anybody?                   | `public_only=True`                                              |
| The same, but asking a DNS provider I choose       | `public_only=True, dns_servers=["https://9.9.9.9/dns-query"]`    |
| Does this name exist on a particular DNS server?   | `dns_servers=["10.0.0.53"]`                                     |

## Writing DNS servers

| Form                          | Meaning                                                     |
| ----------------------------- | ----------------------------------------------------------- |
| `"https://1.1.1.1/dns-query"` | DNS over HTTPS. The host must be an IP address              |
| `"10.0.0.53"`                 | Ordinary DNS on port 53                                     |
| `"127.0.0.1:5353"`            | Ordinary DNS on another port                                |
| `"[2606:4700::1111]:53"`      | IPv6 with a port. Without one, the brackets are optional    |

Names such as `https://dns.google/dns-query` are not accepted, because finding that server would itself need DNS.

## What is a private address

`public_only` refuses addresses that are reserved for special purposes and cannot be reached over the internet. They
include private networks (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), the machine itself (`127.0.0.0/8`),
link-local addresses such as the cloud metadata service at `169.254.169.254`, carrier-grade NAT (`100.64.0.0/10`, also
used by Tailscale), and the IPv6 equivalents.

The check applies to every step of a redirect chain. It covers addresses written directly in a URL as well as addresses
that come from DNS, and a refused address is never contacted.

## Find links that only work internally

Check twice and compare:

```python
both = links.with_columns(
    uc.resolves("url").alias("works_here"),
    uc.resolves("url", public_only=True).alias("works_publicly"),
)
internal_only = both.filter(pl.col("works_here") & ~pl.col("works_publicly"))
```
