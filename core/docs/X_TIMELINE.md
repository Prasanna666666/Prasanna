# Optional manual X posts read

The offline X Archive stays independent. The separately enabled live option
uses the official [user posts endpoint](https://docs.x.com/x-api/users/get-posts).
It reads one owner-entered numeric account ID, at most five posts, with no
pagination, retries, search, background refresh or write operations. The
provider may charge credits according to its [pricing rules](https://docs.x.com/x-api/getting-started/pricing);
Atlas does not assert an account-specific rate or purchase credits.

The owner enables the optional Core route and separately reviews and confirms
each metered request. The signed local route issues a short-lived, single-use
permit for the same owner, account and cap. The access token is entered only
for that read, never stored or shown again. Atlas sends it only to fixed
public X HTTPS with no redirects or ambient proxy; the post contents are
inert text and never reach a model, local index, notification or action. The
tests use a fake transport only. No account or real billed call is needed.
