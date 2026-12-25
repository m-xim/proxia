MONOSANS_HTTP = "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt"
MONOSANS_SOCKS5 = "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks5.txt"
HPROXY_HTTP = "https://raw.githubusercontent.com/hproxy-com/free-proxy-list/refs/heads/main/http.txt"
HPROXY_SOCKS5 = "https://raw.githubusercontent.com/hproxy-com/free-proxy-list/refs/heads/main/socks5.txt"
PROXIFLY_COUNTRY = (
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/countries/{country}/data.txt"
)
FUSIONPROXIES_COUNTRY = (
    "https://raw.githubusercontent.com/FusionProxies/free-proxy-list/main/proxies/countries/{country}.txt"
)
PROXYSCRAPE_URL = (
    "https://api.proxyscrape.com/v4/free-proxy-list/get"
    "?request=display_proxies&country={country}&protocol={protocol}&proxy_format=protocolipport&format=text"
)
PROXMINT_COUNTRY_URL = "https://proxmint.com/api/free-proxies?country={country}&protocol={protocol}&format=json"
MAXIMILIANFEIX_COUNTRY = "https://raw.githubusercontent.com/maximilianfeix/free-proxy-list/main/countries/{country}.txt"
ADVFP_COUNTRY_URL = "https://fp.advanced.name/v1/all/{country}/1.json"
PROXYCHECK_COUNTRY_URL = "https://proxycheck.app/api/v1/public-proxies?page=1&limit=200&country={country}"

# Curated GitHub proxy lists.
HTTP_SOURCES: tuple[str, ...] = (
    MONOSANS_HTTP,
    HPROXY_HTTP,
    "https://api.openproxylist.xyz/http.txt",
    "https://raw.githubusercontent.com/6yyn/free-proxy-list/refs/heads/main/http.txt",
    "https://raw.githubusercontent.com/ALIILAPRO/Proxy/main/http.txt",
    "https://raw.githubusercontent.com/B4RC0DE-TM/proxy-list/main/HTTP.txt",
    "https://raw.githubusercontent.com/ClearProxy/checked-proxy-list/main/http/raw/all.txt",
    "https://raw.githubusercontent.com/Dahono-com/free-proxy-list/refs/heads/main/proxies/https.txt",
    "https://raw.githubusercontent.com/EDT-Pages/Proxy-List/refs/heads/main/data/http.json",
    "https://raw.githubusercontent.com/ErcinDedeoglu/proxies/main/proxies/http.txt",
    "https://raw.githubusercontent.com/ErcinDedeoglu/proxies/main/proxies/https.txt",
    "https://raw.githubusercontent.com/Ian-Lusule/Proxies/main/proxies/http.txt",
    "https://raw.githubusercontent.com/MuRongPIG/Proxy-Master/main/http.txt",
    "https://raw.githubusercontent.com/MuhammadUsamaMX/Free-Proxy-Hunter/refs/heads/main/proxies/https.txt",
    "https://raw.githubusercontent.com/NikolaiT/free-proxy-list/refs/heads/main/proxies/http_working.txt",
    "https://raw.githubusercontent.com/ProxcyDev/Proxies/refs/heads/master/http.txt",
    "https://raw.githubusercontent.com/ProxyScrape/free-proxy-list/refs/heads/main/proxies/protocols/http/data.txt",
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
    "https://raw.githubusercontent.com/Tianndev/free-proxy/refs/heads/main/proxy/http.txt",
    "https://raw.githubusercontent.com/VPSLabCloud/VPSLab-Free-Proxy-List/main/http_all.txt",
    "https://raw.githubusercontent.com/Zaeem20/FREE_PROXIES_LIST/master/http.txt",
    "https://raw.githubusercontent.com/ObcbO/getproxy/master/file/http.txt",
    "https://raw.githubusercontent.com/ObcbO/getproxy/master/file/https.txt",
    "https://raw.githubusercontent.com/adasd223/http-proxy-list-2026/main/http.txt",
    "https://raw.githubusercontent.com/claude89757/free_https_proxies/main/https_proxies.txt",
    "https://raw.githubusercontent.com/databay-labs/free-proxy-list/master/http.txt",
    "https://raw.githubusercontent.com/dpangestuw/Free-Proxy/refs/heads/main/http_proxies.txt",
    "https://raw.githubusercontent.com/elliottophellia/proxylist/refs/heads/master/results/http/global/http_checked.txt",
    "https://raw.githubusercontent.com/hproxy-com/free-proxy-list/refs/heads/main/https.txt",
    "https://raw.githubusercontent.com/im-razvan/proxy_list/main/http.txt",
    "https://raw.githubusercontent.com/iplocate/free-proxy-list/main/protocols/http.txt",
    "https://raw.githubusercontent.com/iplocate/free-proxy-list/main/protocols/https.txt",
    "https://raw.githubusercontent.com/jetkai/proxy-list/main/online-proxies/txt/proxies-http.txt",
    "https://raw.githubusercontent.com/jetkai/proxy-list/main/online-proxies/txt/proxies-https.txt",
    "https://raw.githubusercontent.com/komutan234/Proxy-List-Free/main/proxies/http.txt",
    "https://raw.githubusercontent.com/mmpx12/proxy-list/master/http.txt",
    "https://raw.githubusercontent.com/mmpx12/proxy-list/master/https.txt",
    "https://raw.githubusercontent.com/officialputuid/KangProxy/refs/heads/main/http/http.txt",
    "https://raw.githubusercontent.com/officialputuid/KangProxy/refs/heads/main/https/https.txt",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/http/data.txt",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/https/data.txt",
    "https://raw.githubusercontent.com/proxio-io/proxy-list/refs/heads/main/http.txt",
    "https://raw.githubusercontent.com/proxmint/free-proxy-list/refs/heads/main/proxies/http.txt",
    "https://raw.githubusercontent.com/proxy-monster/free-proxy-list/main/protocols/http.txt",
    "https://raw.githubusercontent.com/proxy-monster/free-proxy-list/main/protocols/https.txt",
    "https://www.proxy-list.download/api/v1/get?type=http",
    "https://raw.githubusercontent.com/proxy-free/free-proxy-list/main/http.txt",
    "https://raw.githubusercontent.com/prxchk/proxy-list/main/http.txt",
    "https://raw.githubusercontent.com/r00tee/Proxy-List/main/Https.txt",
    "https://raw.githubusercontent.com/rdavydov/proxy-list/main/proxies/http.txt",
    "https://raw.githubusercontent.com/relayglass/free-proxy-list/main/protocol/http/http.txt",
    "https://raw.githubusercontent.com/roosterkid/openproxylist/main/HTTPS_RAW.txt",
    "https://raw.githubusercontent.com/saisuiu/Lionkings-Http-Proxys-Proxies/main/free.txt",
    "https://raw.githubusercontent.com/stormsia/proxy-list/refs/heads/main/http.txt",
    "https://raw.githubusercontent.com/scidam/proxy-list/master/proxy.json",
    "https://raw.githubusercontent.com/shiftytr/proxy-list/master/proxy.txt",
    "https://raw.githubusercontent.com/sunny9577/proxy-scraper/master/generated/http_proxies.txt",
    "https://raw.githubusercontent.com/vakhov/fresh-proxy-list/master/http.txt",
    "https://raw.githubusercontent.com/vmheaven/VMHeaven.io-Free-Proxy-List/refs/heads/main/http.txt",
    "https://raw.githubusercontent.com/vmheaven/VMHeaven.io-Free-Proxy-List/refs/heads/main/https.txt",
    "https://raw.githubusercontent.com/vmheaven/VMHeaven.io-Free-Proxy-List/refs/heads/main/verified/http.txt",
    "https://raw.githubusercontent.com/vmheaven/VMHeaven.io-Free-Proxy-List/refs/heads/main/verified/https.txt",
    "https://raw.githubusercontent.com/zloi-user/hideip.me/refs/heads/main/connect.txt",
    "https://raw.githubusercontent.com/zloi-user/hideip.me/refs/heads/main/http.txt",
    "https://raw.githubusercontent.com/zloi-user/hideip.me/refs/heads/main/https.txt",
    "https://proxyspace.pro/http.txt",
    "https://proxyspace.pro/https.txt",
)

SOCKS5_SOURCES: tuple[str, ...] = (
    MONOSANS_SOCKS5,
    HPROXY_SOCKS5,
    "https://api.openproxylist.xyz/socks5.txt",
    "https://raw.githubusercontent.com/ALIILAPRO/Proxy/main/socks5.txt",
    "https://raw.githubusercontent.com/Argh94/Proxy-List/refs/heads/main/SOCKS5.txt",
    "https://raw.githubusercontent.com/B4RC0DE-TM/proxy-list/main/SOCKS5.txt",
    "https://raw.githubusercontent.com/ClearProxy/checked-proxy-list/main/socks5/raw/all.txt",
    "https://raw.githubusercontent.com/EDT-Pages/Proxy-List/refs/heads/main/data/socks5.json",
    "https://raw.githubusercontent.com/ErcinDedeoglu/proxies/main/proxies/socks5.txt",
    "https://raw.githubusercontent.com/Ian-Lusule/Proxies/main/proxies/socks5.txt",
    "https://raw.githubusercontent.com/MuRongPIG/Proxy-Master/main/socks5.txt",
    "https://raw.githubusercontent.com/NikolaiT/free-proxy-list/refs/heads/main/proxies/socks5_working.txt",
    "https://raw.githubusercontent.com/ObcbO/getproxy/master/file/socks5.txt",
    "https://raw.githubusercontent.com/ProxyScrape/free-proxy-list/refs/heads/main/proxies/protocols/socks5/data.txt",
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt",
    "https://raw.githubusercontent.com/Zaeem20/FREE_PROXIES_LIST/master/socks5.txt",
    "https://raw.githubusercontent.com/adasd223/http-proxy-list-2026/main/socks5.txt",
    "https://raw.githubusercontent.com/databay-labs/free-proxy-list/master/socks5.txt",
    "https://raw.githubusercontent.com/dpangestuw/Free-Proxy/refs/heads/main/socks5_proxies.txt",
    "https://raw.githubusercontent.com/elliottophellia/proxylist/refs/heads/master/results/socks5/global/socks5_checked.txt",
    "https://raw.githubusercontent.com/hookzof/socks5_list/master/proxy.txt",
    "https://raw.githubusercontent.com/im-razvan/proxy_list/main/socks5.txt",
    "https://raw.githubusercontent.com/iplocate/free-proxy-list/main/protocols/socks5.txt",
    "https://raw.githubusercontent.com/jetkai/proxy-list/main/online-proxies/txt/proxies-socks5.txt",
    "https://raw.githubusercontent.com/komutan234/Proxy-List-Free/main/proxies/socks5.txt",
    "https://raw.githubusercontent.com/litportnet/free-proxy-list/refs/heads/main/proxies/socks5.txt",
    "https://raw.githubusercontent.com/officialputuid/KangProxy/refs/heads/main/socks5/socks5.txt",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/socks5/data.txt",
    "https://raw.githubusercontent.com/proxmint/free-proxy-list/refs/heads/main/proxies/socks5.txt",
    "https://raw.githubusercontent.com/proxy-monster/free-proxy-list/main/protocols/socks5.txt",
    "https://www.proxy-list.download/api/v1/get?type=socks5",
    "https://raw.githubusercontent.com/proxy-free/free-proxy-list/main/socks5.txt",
    "https://raw.githubusercontent.com/prxchk/proxy-list/main/socks5.txt",
    "https://raw.githubusercontent.com/r00tee/Proxy-List/main/Socks5.txt",
    "https://raw.githubusercontent.com/rdavydov/proxy-list/main/proxies/socks5.txt",
    "https://raw.githubusercontent.com/relayglass/free-proxy-list/main/protocol/socks5/socks5.txt",
    "https://raw.githubusercontent.com/roosterkid/openproxylist/main/SOCKS5_RAW.txt",
    "https://raw.githubusercontent.com/stormsia/proxy-list/refs/heads/main/socks5.txt",
    "https://raw.githubusercontent.com/vakhov/fresh-proxy-list/master/socks5.txt",
    "https://raw.githubusercontent.com/vmheaven/VMHeaven.io-Free-Proxy-List/refs/heads/main/socks5.txt",
    "https://raw.githubusercontent.com/zloi-user/hideip.me/refs/heads/main/socks5.txt",
    "https://proxyspace.pro/socks5.txt",
)

# Untyped feeds checked for HTTP and SOCKS5.
MIXED_SOURCES: tuple[str, ...] = (
    "https://raw.githubusercontent.com/FusionProxies/free-proxy-list/main/proxies/all.txt",
    "https://raw.githubusercontent.com/ProxyHatCom/free-proxy-list/main/proxies/all.txt",
    "https://raw.githubusercontent.com/almroot/proxylist/master/list.txt",
    "https://raw.githubusercontent.com/clarketm/proxy-list/master/proxy-list-raw.txt",
    "https://raw.githubusercontent.com/hendrikbgr/Free-Proxy-Repo/master/proxy_list.txt",
    "https://raw.githubusercontent.com/iddono13/proxy-list/main/proxies.txt",
    "https://raw.githubusercontent.com/opsxcq/proxy-list/master/list.txt",
    "https://raw.githubusercontent.com/themiralay/Proxy-List-World/refs/heads/master/data.txt",
)
