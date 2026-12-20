add_library(3rdparty_protobuf INTERFACE)
if (USE_SYSTEM_PROTOBUF)
	pkg_check_modules(PROTOBUF REQUIRED IMPORTED_TARGET protobuf>=33.0.0)
	target_link_libraries(3rdparty_protobuf INTERFACE PkgConfig::PROTOBUF)
	set(PROTOBUF_DIR "${CMAKE_SOURCE_DIR}/rpcs3/Emu/NP/generated")
	execute_process(COMMAND protoc --cpp_out=${PROTOBUF_DIR} --proto_path=${PROTOBUF_DIR} np2_structs.proto RESULT_VARIABLE PROTOBUF_CMD_ERROR)
	if(PROTOBUF_CMD_ERROR AND NOT PROTOBUF_CMD_ERROR EQUAL 0)
		message(FATAL_ERROR "protoc failed to regenerate protobuf files.")
	endif()
else()
	option(protobuf_INSTALL "Install protobuf binaries and files" OFF)
	option(protobuf_BUILD_TESTS "Build tests" OFF)
	option(protobuf_BUILD_CONFORMANCE "Build conformance tests" OFF)
	option(protobuf_BUILD_EXAMPLES "Build examples" OFF)
	option(protobuf_BUILD_PROTOBUF_BINARIES "Build protobuf libraries and protoc compiler" ON)
	option(protobuf_BUILD_PROTOC_BINARIES "Build libprotoc and protoc compiler" OFF)
	option(protobuf_BUILD_LIBPROTOC "Build libprotoc" OFF)
	option(protobuf_BUILD_LIBUPB "Build libupb" OFF)
	option(protobuf_ALLOW_CCACHE "Adjust build flags to allow for ccache support." ON)
	option(protobuf_DISABLE_RTTI "Remove runtime type information in the binaries" OFF)
	option(protobuf_FORCE_FETCH_DEPENDENCIES "Force all dependencies to be downloaded from GitHub.  Local installations will be ignored." OFF)
	option(protobuf_LOCAL_DEPENDENCIES_ONLY "Prevent downloading any dependencies from GitHub. If this option is set, the dependency must be available locally as an installed package." OFF)
	option(protobuf_BUILD_SHARED_LIBS "Build Shared Libraries" OFF)
	option(protobuf_MSVC_STATIC_RUNTIME "Link static runtime libraries" OFF)

	# protobuf's cmake falls back to FetchContent for Abseil with the mutable tag
	# 20250512.1 when no system absl is found. Fetch it here first at the exact
	# commit that tag resolves to, so a clean configure always resolves the same
	# source; pass -DFETCHCONTENT_SOURCE_DIR_ABSL=<checkout> to build offline.
	# The project keeps host absl out of the closure (USE_SYSTEM_PROTOBUF=OFF).
	include(FetchContent)
	if(NOT TARGET absl::strings)
		FetchContent_Declare(absl
			GIT_REPOSITORY https://github.com/abseil/abseil-cpp.git
			GIT_TAG 76bb24329e8bf5f39704eb10d21b9a80befa7c81)
		set(ABSL_BUILD_TESTING OFF CACHE BOOL "" FORCE)
		FetchContent_MakeAvailable(absl)
	endif()

	add_subdirectory(protobuf EXCLUDE_FROM_ALL)
	target_include_directories(3rdparty_protobuf SYSTEM INTERFACE protobuf/src)
	target_link_libraries(3rdparty_protobuf INTERFACE libprotobuf)
endif()
