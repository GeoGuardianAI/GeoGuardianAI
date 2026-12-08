import argparse
import os

from ai.embedding_service.bge import BGEEmbeddingModel


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Explicitly download and cache the configured BGE-small model."
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="allow this command to access the network and cache model files",
    )
    parser.add_argument(
        "--cache-dir",
        help="model cache directory (defaults to the configured GeoGuardian cache)",
    )
    args = parser.parse_args()
    if not args.download:
        parser.error("Pass --download to explicitly allow model downloads.")

    os.environ["GEOGUARDIAN_EMBEDDING_PROVIDER"] = "sentence_transformers"
    os.environ["GEOGUARDIAN_EMBEDDING_LOCAL_ONLY"] = "false"
    if args.cache_dir:
        os.environ["GEOGUARDIAN_EMBEDDING_CACHE_DIR"] = args.cache_dir

    embedder = BGEEmbeddingModel()
    embedder.initialize()
    print(
        f"Cached {embedder.embedding_model} "
        f"({embedder.embedding_dimension} dimensions) in {embedder.cache_dir}"
    )


if __name__ == "__main__":
    main()
