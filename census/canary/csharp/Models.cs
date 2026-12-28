namespace Canary;

public sealed record RenderInput
{
    public required string Project { get; init; }

    public required string Template { get; init; }

    public string? FakeField { get; init; }

    [JsonIgnore]
    public string? IdempotencyKey { get; init; }

    internal string? Trace { get; init; }
}

public sealed record ThumbnailOptions(int? Width = null)
{
    public const int MaxWidth = 2000;

    internal int Retries;
}
