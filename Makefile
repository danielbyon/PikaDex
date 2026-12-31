.PHONY: bootstrap format lint

bootstrap:
	@bash Scripts/bootstrap-swift-format

format lint:
	@bash Scripts/swift-format "$@"
