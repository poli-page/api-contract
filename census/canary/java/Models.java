public record RenderInput(
    String project,
    @Nullable String fakeField,
    String template,
    @JsonIgnore String idempotencyKey) {}

public final class ThumbnailOptions {
  public static final int MAX_WIDTH = 2000;
  @Nullable public Integer width;
  private Integer retries;
}
